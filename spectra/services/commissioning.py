"""THE COMMISSIONING GROUND-TRUTH TEST — gray-code the composition, decode
where every pixel is, and judge the result against a comparison that was
frozen before the run.

THE PLAN'S OWN ARGUMENT FOR WHY THIS EXISTS (§8, and it is the whole
point): "commissioning an already-working device means the correct answer
exists before the test runs, so the result is judged against truth instead
of admired for plausibility — the same instinct as breaking your own
instrument to prove it can fail." His `tv-mapper` is a composition his eyes
have validated for months: 560 pixels of TV backlight plus four sconce
segments across two more fixtures, in a stored order. That is the richest
ground truth in the room, and this test spends about thirty-five seconds
against it.

THE FROZEN COMPARISON IS NOT HERE. It is
`spectra/services/commission_compare.py`, which quotes the plan's table
verbatim and judges every row by rules fixed in advance. This module's job
ends at handing that one a decode; it never decides whether a run passed.

WHAT IS GENUINELY NEW HERE, and it is only three things:

  1. the composition -> global pixel index resolution (below),
  2. the capture LOOP: ~22 patterns over ONE continuous hold, and
  3. WHICH SLICE of that composition a run addresses — see "WHAT IS BEING
     COMMISSIONED" below. Per the captain's ruling of 2026-09-01 the
     useful run is per FIXTURE, because the stitched whole cannot be
     resolved from any pose at the frame size the wire carries.

Everything else is machinery that already exists and is reused rather than
rebuilt — which is the standing rule on this path:

  * the phone session, its frames, its exposure lock and its refusals:
    `mapping_session` (this run turns on its full-resolution ring, since
    736 pixels cannot be resolved by 2304 map-grid cells, and turns it off
    again in a `finally`);
  * the held room: `flare_preview_hold.open_program_hold` — the ONE hold,
    with its snapshot, deadline, independent sweep, 3-minute ceiling and
    restart recovery. A commissioning run is one `PreviewProgram` like any
    preview;
  * the substitution: a copy-mapped carrier cannot be lit in parts, so the
    patterns are driven through the fixtures' own direct virtuals exactly
    as `room_mapping`'s run already does (`emitters.substitutes_for`);
  * bringing an idle substitute up and putting it back:
    `room_mapping.activate_for_capture` / `deactivate_after_capture`;
  * the fixture's own firmware brightness, read and MEASURED AS IS
    (`fixture_brightness.measured_as_is` — Home Assistant's, never written
    since 2026-10-12): a run at 10% brightness measures the dimmer, which
    this codebase learned the hard way, so the run warns and names it;
  * every named refusal: `mapping_refusals`.

ONE CONTINUOUS HOLD, deliberately, where the MAP's run is a chain of short
ones. The reasons are different acts, not a change of mind: a map's
emitters are independent measurements, so releasing the room between them
costs nothing and buys "restorable at any instant". A gray-code STACK is
ONE measurement — every capture in it is differenced against the same dark
and full reference from the same pose with the same exposure — so a room
that came back to life half way through would silently put the show's own
light into the middle of the stack. The whole stack is ~35 s, comfortably
inside the hold's own 3-minute ceiling, and the ceiling still applies.

RUN IT TWICE (the brief's point 4): `repeat=2` runs the whole thing again,
in its own fresh hold, and reports how far the two independent decodes
disagree (`gray_code.agreement`). That is not one of the frozen rows — it
is the instrument's own noise floor, which is what makes a disagreement
with the stored truth readable.

NEVER A JUDGMENT CALL AT RUNTIME. This run either produces a decode and
hands it to the frozen table, or it refuses BY NAME with nothing written.

WHAT THE FIRST FIELD RUNS TAUGHT (2026-09-01, twice, identically): the
mechanics were clean — 22 captures, ~42 s, the substitution right, the room
restored — and it decoded 0 of 736 with abundant light in the frame,
because his camera images the WHOLE composition into a few dozen pixels
from where it stands. Every pattern and its inverse landed on the same
camera pixels and cancelled. Nothing downstream could see that: the frozen
table read "0 of 736" and attributed it to occlusion or blob-merge, which
points at his room for what was a pose the instrument cannot read. Two
things came of it and both are load-bearing here. The run now asks whether
the camera can resolve the composition AT ALL from the reference pair alone
— two captures, about four seconds — and refuses by name rather than
spending the room's dark time to reach a verdict about the wrong thing
(`gray_code.resolution_report`, `MIN_CAMERA_PX_PER_INDEX`). And every
decode now carries its own per-bit contrast (`Decode.bit_contrast`), so a
future failure says WHERE it died in its own response instead of needing
frames nobody kept.

AND WHAT THE CAPTAIN RULED ONCE THAT WAS UNDERSTOOD: ask a smaller
question. 736 pixels need ~1,472 camera pixels of imaged strip and the
whole border of the 320x180 frame the phone sends is ~1,000, so the
stitched composition is out of reach FROM ANY POSE — while one sconce is
88 pixels needing ~176, which a phone can frame easily. So a run takes
TARGETS (`slice_composition`, `expand_targets`), each judged by the same
frozen table against the stored composition's own slice of ground truth
and folded back into one table of the same five rows
(`commission_compare.aggregate`). The wire's frame contract was NOT
widened to make the whole one fit; that decision is his. And because a
smaller question is easier to answer WRONGLY, the resolution boundary is
now conservative on his own instruction — a target inside
`gray_code.RESOLUTION_SAFETY_FACTOR` of the Nyquist bar refuses as
MARGINAL rather than returning the plausible neighbour a flipped low bit
decodes to.
"""
from __future__ import annotations

import json
import logging
import math
import os
import tempfile
import time
from dataclasses import dataclass, field
from typing import Any, Optional

import numpy as np

from spectra import config
from spectra.models.scene import (SceneColorAssignment, SceneDeviceConfig,
                                  SceneV2)
from spectra.services import commission_compare as compare
from spectra.services import emitters as emitters_mod
from spectra.services import (ambient_stability, capture_settings,
                              fixture_brightness, flare_preview_hold,
                              short_exposure, stream_lag,
                              gray_code, mapping_refusals, mapping_session,
                              room_mapping, run_stop)

logger = logging.getLogger(__name__)

#: The pattern lamp: fx/effects/pixelPattern.py, one character per effect
#: pixel. Registry-exempt on purpose (it is an instrument) — see that
#: module's docstring, and `pixelRange`'s, for the same discipline.
PATTERN_EFFECT_TYPE = "pixelPattern"
DARK_EFFECT_TYPE = room_mapping.MAP_EFFECT_TYPE
WHITE = room_mapping.WHITE
BLACK = room_mapping.BLACK
WRITE_TRANSITION_MS = room_mapping.WRITE_TRANSITION_MS

#: The plan's own budget: "~22 captures at ~1.5 s". A capture is a settle
#: (the write has to actually land, through the same per-device delay every
#: other write goes through) plus a window of frames to average.
#:
#: IT IS THE FLOOR, NOT THE WAIT. Since 2026-12-25 every capture waits
#: `capture_settings.widen_settle(SETTLE_S, lag)` for a lag measured at this
#: read's OWN frame size (`_measure_lag`) — House's HOUS-372-8 review: a
#: fixed 0.6 s against a stream 1.1-1.5 s behind the room is what let two
#: sconce readings "complete" and store verdict `fail` on Sep 24.
SETTLE_S = 0.6
#: THE LONGEST SETTLE THIS RUN CAN EVER WAIT — the widening of a lag sitting
#: exactly on the refusal bound. Anything past the bound refuses instead
#: (`mapping_refusals.commission_stream_lag`), so this is a real ceiling and
#: not merely a typical value: it is what the hold ceiling below is derived
#: from, before the lag has been measured and could be asked. NAMED
#: `WIDEST_SETTLE_S` rather than MAX_SETTLE_S because `room_mapping` already
#: owns a `MAX_SETTLE_S` and it is a different idea (the bound on a caller's
#: settle OVERRIDE, `clamp_settle`), which this run has none of.
WIDEST_SETTLE_S = capture_settings.widen_settle(
    SETTLE_S, capture_settings.STREAM_LAG_REFUSAL_S)
#: WHAT THE LAG MEASUREMENT ITSELF COSTS: the dark pre-roll (see
#: `_measure_lag` for why it is the refusal bound and not SETTLE_S), the
#: baseline window, and the WHOLE sample window. Paid ONCE per run, never
#: per target or per pass.
#:
#: NOT A WORST CASE SINCE 2026-12-26 but the ordinary cost, and the change
#: is the point: the window used to end at the first answer the crossing
#: gave, which on a camera with any noise at all was a near-zero lag read
#: off the still-dark room (`stream_lag.measure` carries the measurement).
#: The whole window is what makes the number real, so ~10 s per run is what
#: a trustworthy number costs.
LAG_PROBE_S = (capture_settings.STREAM_LAG_REFUSAL_S
               + capture_settings.STREAM_LAG_BASELINE_S
               + capture_settings.STREAM_LAG_SAMPLE_WINDOW_S)
#: WHAT ONE PASS ROUGHLY COSTS, for the night run's planned-end bound and
#: for nothing else (spectra/services/night_run.price_items).
#:
#: A pass is a dark reference, a full reference, 2xbits_needed(pixels)
#: gray-code patterns and a CLOSING dark reference (the ambient gate's one
#: lamp-free reading) over ONE hold — about 23 captures and ~37 seconds for
#: his whole tv-mapper composition (this module's own docstring). The real
#: number depends on a pixel count that cannot be resolved without the
#: stored composition and a live virtual read, so the night run prices a
#: commissioning item at this NOMINAL and SAYS SO in the record rather than
#: presenting a precision it does not have. It is deliberately generous.
#:
#: IT IS NEVER USED FOR THE HOLD CEILING. Each run still derives its own
#: ceiling from its own real plan; this is only ever compared against how
#: much of the night is left.
#:
#: RAISED FROM 60 TO 150 ON 2026-12-25, with the widened settles. 60 s was
#: already the whole of a sconce at House's measured 1.1-1.5 s lag (17
#: pictures x a 1.7-2.3 s settle plus the 0.9 s windows is 45-55 s, and the
#: probe is on top), and at a lag sitting on the refusal bound a sconce is
#: about 128 s. Under-pricing this bound is the one direction that costs
#: something real — the night would START an item it cannot finish before
#: 05:30 — where over-pricing only declines one it might have fitted, and
#: says so. So this is the WORST CASE the protocol now permits, rounded up,
#: and it stays deliberately generous.
NOMINAL_PASS_S = 150.0
CAPTURE_S = 0.9
#: Frames a capture must actually have. Below this the run refuses rather
#: than decoding a stack built from single frames.
MIN_FRAMES = 2
#: THE FRAME SIZE THIS RUN READS AT, and the whole reason it is not the
#: map's own 320x180: 736 pixels need ~1,472 camera pixels of imaged strip
#: and that frame's entire perimeter is 1,000, so no pose could ever have
#: worked. `spectra/services/capture_settings.py` carries the derivation;
#: the session negotiates DOWN to whatever the camera actually has and the
#: run reports the rung it got.
READ_PROFILE = capture_settings.COMMISSION_PROFILE
#: How long to wait for the client to start sending at that size before
#: refusing by name. Two seconds is several frames at any tap rate, and a
#: client that can only reach a smaller rung settles immediately rather
#: than spending this.
FRAME_SWITCH_WAIT_S = 4.0


def capture_window(exposure_time: Optional[int], tap_fps: float
                   ) -> tuple[float, Optional[str]]:
    """This run's CAPTURE window, widened if the requested integration time
    cannot deliver MIN_FRAMES inside the shipped one — and the refusal when
    no window can.

    THE COUPLING, which is easy to leave silent: a capture averages
    whatever ARRIVED in its window, so at a fixed camera rate the window
    length IS the frame count. A sensor integrating for 1/5 s produces at
    most 5 frames a second and one integrating for 1/2 s at most 2, so
    asking for a long exposure and leaving CAPTURE_S at 0.9 s would quietly
    take the stack down to one frame a capture — no average, and every
    capture's noise landing whole in the decode. See
    `capture_settings.achievable_fps`.

    WITH NO MANUAL EXPOSURE ASKED FOR THIS IS AN EXACT PASS-THROUGH: a run
    that asks for nothing runs the shipped protocol, unchanged."""
    if not exposure_time:
        return CAPTURE_S, None
    fps = capture_settings.achievable_fps(tap_fps, exposure_time)
    need = capture_settings.min_capture_s(MIN_FRAMES, fps)
    if need > room_mapping.MAX_CAPTURE_S:
        return CAPTURE_S, mapping_refusals.exposure_too_long(
            (exposure_time or 0) * capture_settings.EXPOSURE_UNIT_S, fps,
            MIN_FRAMES, room_mapping.MAX_CAPTURE_S)
    return max(CAPTURE_S, need), None
#: The hold's heartbeat window. A run drives its own hold synchronously; if
#: it dies mid-stack the sweep reverts within this + SWEEP_INTERVAL_S with
#: nothing else needing to have run.
HOLD_HEARTBEAT_S = 30.0
#: Kept results. Bounded like every other log in this codebase.
MAX_STORED_RESULTS = 20


# ── the composition ────────────────────────────────────────────────────────

@dataclass
class Composition:
    """The thing being commissioned: the stored mapper's segments, in the
    order it stores them, resolved down to WHICH VIRTUAL AND WHICH EFFECT
    PIXEL each composition index is driven through.

    `pixel_map[virtual_id]` is index-aligned with that virtual's own effect
    buffer and holds the composition index each pixel carries, or -1 for a
    pixel this composition does not use. That array IS the wire format's
    input (`gray_code.pattern_string`), so the lamp and the decoder cannot
    disagree about which pixel is which.

    A RANGE IS AN ADDRESSING FACT, NOT A POSITION — the same guardrail
    `spectra/services/emitters.py` states. Nothing here knows or stores
    where a pixel is; that is what the camera is for."""
    mapper_id: str
    segments: list[compare.Segment] = field(default_factory=list)
    pixel_map: dict[str, np.ndarray] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    #: WHICH SLICE OF THE STORED COMPOSITION THIS IS. Empty for the whole
    #: thing (the original behaviour, byte for byte). Otherwise the target
    #: spec that selected it — see `parse_target`.
    target: str = ""
    target_label: str = ""
    #: local index -> the index the same pixel carries in the FULL stored
    #: composition. Identity for a whole-composition run. This is what keeps
    #: a per-target run judged against the stored composition's OWN slice of
    #: ground truth rather than against a re-numbered invention: the gray
    #: code addresses 0..N-1 (which is the entire point — 88 pixels need
    #: ~176 camera pixels where 736 need ~1,472), while every lookup into
    #: the stored layout goes through here.
    global_indices: list[int] = field(default_factory=list)
    #: the FULL composition's pixel count, kept so a slice can say what it
    #: is a slice OF and so the stored layout is always derived at the size
    #: the mapper actually stores.
    source_total: int = 0

    @property
    def total(self) -> int:
        return sum(s.length for s in self.segments)

    @property
    def virtual_ids(self) -> list[str]:
        return sorted(self.pixel_map)

    @property
    def devices(self) -> list[str]:
        return sorted({s.device_id for s in self.segments})

    def indices_for_device(self, device_id: str) -> list[int]:
        return [i for s in self.segments if s.device_id == device_id
                for i in s.indices]

    def as_dict(self) -> dict:
        return {"mapper_id": self.mapper_id, "total": self.total,
                "segments": [s.as_dict() for s in self.segments],
                "virtual_ids": self.virtual_ids, "devices": self.devices,
                "notes": self.notes, "target": self.target,
                "target_label": self.target_label,
                "source_total": self.source_total or self.total,
                "global_start": (self.global_indices[0]
                                 if self.global_indices else 0)}


class CompositionRefused(Exception):
    """This composition cannot be commissioned, and the message says why in
    his words. Raised BEFORE anything is written or held."""


def _grouping(virtual: dict) -> int:
    try:
        return max(1, int(((virtual or {}).get("config") or {}).get("grouping") or 1))
    except (TypeError, ValueError):
        return 1


def _segment_rows(virtual: dict) -> list[tuple[str, int, int]]:
    out = []
    for seg in (virtual or {}).get("segments") or []:
        if isinstance(seg, (list, tuple)) and len(seg) >= 3:
            out.append((str(seg[0]), int(seg[1]), int(seg[2])))
    return out


def _device_pixel_to_effect(virtual: dict) -> dict[tuple[str, int], int]:
    """(device id, device pixel) -> this virtual's own effect-pixel index,
    by the SAME walk the fork's `Virtual._segments_by_device` makes and
    `emitters.carrier_segment_ranges` mirrors: every segment advances
    `data_start` by its own width, gap devices included."""
    group = _grouping(virtual)
    out: dict[tuple[str, int], int] = {}
    data_start = 0
    for device_id, lo, hi in _segment_rows(virtual):
        for p in range(lo, hi + 1):
            out[(device_id, p)] = (data_start + (p - lo)) // group
        data_start += hi - lo + 1
    return out


def resolve_composition(mapper_id: str, virtuals: dict[str, dict],
                        chain: Optional[list[dict]] = None) -> Composition:
    """The stored mapper -> the composition this run will address.

    THE SUBSTITUTION IS THE SAME ONE THE MAP'S RUN MAKES, and for the same
    measured reason: a copy-mapped carrier renders one segment's worth of
    pixels and copies it to every segment, so a pattern written to it would
    appear identically on all five segments and identify nothing
    (`scripts/check_copy_carrier_wave.py` measured this on the real
    pipeline). The patterns therefore go through each fixture's own DIRECT
    virtual, exactly as `emitters.substitutes_for` already resolves them —
    while the composition's own segment order, which is the ground truth
    for rows 2 and 4, stays the mapper's.

    REFUSES BY NAME rather than commissioning a partial composition: if one
    segment cannot be driven, the pixel COUNT is wrong, and row 1 is judged
    on that count. A quietly smaller denominator would turn a real gap into
    a pass."""
    mapper = (virtuals or {}).get(mapper_id)
    if not mapper:
        raise CompositionRefused(
            f"{mapper_id} is not rendering right now, so there is nothing to "
            f"commission. Check Disco Lights is driving the room, then press "
            f"Commission again.")
    rows = _segment_rows(mapper)
    if not rows:
        raise CompositionRefused(
            f"{mapper_id} has no segments configured, so there is no stored "
            f"composition to check against.")

    substitutes = dict(emitters_mod.substitutes_for(
        mapper_id, mapper, chain or [], virtuals or {}))
    direct = emitters_mod._splittable(mapper)[0]     # noqa: SLF001 (same module family)

    comp = Composition(mapper_id=mapper_id)
    if direct:
        comp.notes.append(
            f"{mapper_id} spans its own pixels, so the patterns are written "
            f"to it directly — no substitution needed.")
    else:
        comp.notes.append(
            f"{mapper_id} copies one effect onto every segment, so the "
            f"patterns are driven through each fixture's own strip "
            f"({', '.join(sorted(substitutes)) or 'none found'}) — the same "
            f"substitution a mapping run makes.")

    # index_of[(virtual, effect pixel)] -> composition index, built as the
    # mapper's segments are walked IN ITS OWN STORED ORDER. That order is
    # the ground truth rows 2 and 4 are judged against.
    plans: dict[str, dict[int, int]] = {}
    cursor = 0
    for seg_no, (device_id, lo, hi) in enumerate(rows):
        if direct:
            driver_id, driver = mapper_id, mapper
        else:
            driver_id, driver = _driver_for(device_id, substitutes, virtuals)
            if driver is None:
                raise CompositionRefused(
                    f"{mapper_id} segment {seg_no} is backed by {device_id}, "
                    f"and no virtual addresses that fixture's pixels on its "
                    f"own — so this segment cannot be lit separately and the "
                    f"composition cannot be commissioned as stored. Add a "
                    f"plain span virtual for {device_id}, or commission a "
                    f"composition whose fixtures each have one.")
        if _grouping(driver) != 1:
            raise CompositionRefused(
                f"{driver_id} groups {_grouping(driver)} pixels together, so "
                f"individual pixels cannot be addressed and a pixel-level "
                f"ground truth cannot be checked. Commissioning needs "
                f"grouping 1 on the virtual it drives.")
        lookup = _device_pixel_to_effect(driver)
        target = plans.setdefault(driver_id, {})
        for p in range(lo, hi + 1):
            effect_pixel = lookup.get((device_id, p))
            if effect_pixel is None:
                raise CompositionRefused(
                    f"{driver_id} does not carry {device_id} pixel {p}, which "
                    f"{mapper_id} segment {seg_no} names — the stored "
                    f"composition and the live configuration disagree, so "
                    f"there is no ground truth to judge against.")
            if effect_pixel in target:
                raise CompositionRefused(
                    f"{driver_id} pixel {effect_pixel} is claimed by two "
                    f"segments of {mapper_id}, so those pixels cannot be told "
                    f"apart in one run.")
            target[effect_pixel] = cursor + (p - lo)
        comp.segments.append(compare.Segment(
            index=seg_no, device_id=device_id, virtual_id=driver_id,
            start=cursor, end=cursor + (hi - lo), device_start=lo))
        cursor += hi - lo + 1

    for vid, mapping in plans.items():
        size = emitters_mod.effective_pixel_count(virtuals.get(vid) or {})
        arr = np.full(max(size, (max(mapping) + 1) if mapping else 0), -1,
                      dtype=np.int64)
        for effect_pixel, index in mapping.items():
            arr[effect_pixel] = index
        comp.pixel_map[vid] = arr
    comp.source_total = comp.total
    comp.global_indices = list(range(comp.total))
    return comp


# ── WHAT IS BEING COMMISSIONED: a target, not always the whole thing ──────
#
# THE CAPTAIN'S RULING (2026-09-01, after PR #226 proved his whole
# composition unreadable from any pose at the frame size the wire carries):
# commission PER FIXTURE, or per segment, never the stitched whole. The
# arithmetic is the reason and it is not a preference — 736 pixels need
# ~1,472 camera pixels of imaged strip and the entire border of the
# 320x180 frame the phone sends is ~1,000, so no pose exists. One sconce is
# 88 pixels and needs ~176; a segment is smaller still. The wire's frame
# contract is NOT touched to make the whole one fit: that change goes back
# to him or it does not happen.
#
# A target NEVER invents a composition. It selects a subset of the STORED
# mapper's own segments, keeps their identity and their stored order, and
# the frozen table judges it against that slice of the same ground truth.

TARGET_ALL = ""
TARGET_FIXTURES = "fixtures"
#: The two expansions a caller can ask for instead of naming targets one by
#: one. `fixtures` is the captain's default shape; `segments` goes finer
#: still, for a fixture whose own strip is more than a camera can hold.
TARGET_SEGMENTS = "segments"


def parse_target(spec: str) -> tuple[str, str]:
    """`"device:tv-backlight"` / `"segment:3"` / a bare device id -> (kind,
    key). Deliberately tiny and deliberately explicit: an unrecognised
    prefix is a device id, never a silent whole-composition run."""
    text = str(spec or "").strip()
    if not text:
        return "all", ""
    lowered = text.lower()
    for prefix, kind in (("device:", "device"), ("fixture:", "device"),
                         ("segment:", "segment"), ("seg:", "segment")):
        if lowered.startswith(prefix):
            return kind, text[len(prefix):].strip()
    return "device", text


def target_label(kind: str, key: str, comp: "Composition") -> str:
    if kind == "device":
        return key
    if kind == "segment":
        seg = next((s for s in comp.segments if str(s.index) == str(key)), None)
        return (f"segment {key} ({seg.device_id} "
                f"{seg.start}-{seg.end})") if seg else f"segment {key}"
    return comp.mapper_id


def expand_targets(comp: "Composition", specs: Optional[list[str]]
                   ) -> list[str]:
    """The target list this run will walk, in a deterministic order.

    An EMPTY list is the whole composition — today's behaviour, unchanged,
    so nothing that already calls this module moves. `fixtures` /
    `segments` expand against the stored composition itself, which is why
    a room that gains a fixture gains a target with nothing to migrate."""
    specs = [str(x).strip() for x in (specs or []) if str(x).strip()]
    if not specs:
        return [TARGET_ALL]
    out: list[str] = []
    for spec in specs:
        low = spec.lower()
        if low == TARGET_FIXTURES:
            out.extend(f"device:{d}" for d in comp.devices)
        elif low == TARGET_SEGMENTS:
            out.extend(f"segment:{s.index}" for s in comp.segments)
        elif low in ("all", "whole", "composition"):
            out.append(TARGET_ALL)
        else:
            out.append(spec)
    # deterministic, de-duplicated, stored order preserved
    seen, ordered = set(), []
    for spec in out:
        if spec not in seen:
            seen.add(spec)
            ordered.append(spec)
    return ordered or [TARGET_ALL]


def slice_composition(comp: "Composition", spec: str) -> "Composition":
    """One target's own composition: the SAME resolved pixels, re-addressed
    0..N-1 for the gray code, with `global_indices` remembering where each
    of them sits in the stored whole.

    THE RE-ADDRESSING IS THE POINT, and it is not cosmetic. The gray code's
    resolution demand is set by the count it has to address — 88 pixels
    need `bits_needed(88)` = 7 patterns over a two-index finest period,
    where 736 need 10 over the same period spread ~8x thinner. Addressing a
    fixture's 88 pixels as global indices 560..647 would keep the 10-bit
    stack and buy nothing.

    WHAT IS NOT RE-INVENTED: the segments keep their own stored `index`,
    device and virtual, and `global_indices` maps every local index back,
    so the frozen table is judged against the stored composition's own
    slice of ground truth and never against a renumbering.

    REFUSES BY NAME when a target names nothing — an empty target would
    otherwise commission zero pixels and pass row 1 vacuously."""
    kind, key = parse_target(spec)
    if kind == "all":
        return comp
    if kind == "device":
        wanted = [s for s in comp.segments if s.device_id == key]
        if not wanted:
            raise CompositionRefused(
                f"{comp.mapper_id} has no segment backed by {key!r}, so "
                f"there is nothing to commission for it. Its fixtures are: "
                f"{', '.join(comp.devices) or 'none'}.")
    elif kind == "segment":
        wanted = [s for s in comp.segments if str(s.index) == str(key)]
        if not wanted:
            raise CompositionRefused(
                f"{comp.mapper_id} has no segment {key!r}. It stores "
                f"{len(comp.segments)} segments, numbered 0 to "
                f"{len(comp.segments) - 1}.")
    else:                                       # unreachable via parse_target
        raise CompositionRefused(f"unknown commissioning target {spec!r}")

    out = Composition(mapper_id=comp.mapper_id, notes=list(comp.notes),
                      target=spec,
                      target_label=target_label(kind, key, comp),
                      source_total=comp.source_total or comp.total)
    cursor = 0
    globals_: list[int] = []
    for seg in wanted:
        out.segments.append(compare.Segment(
            index=seg.index, device_id=seg.device_id,
            virtual_id=seg.virtual_id,
            start=cursor, end=cursor + seg.length - 1,
            device_start=seg.device_start))
        globals_.extend(range(seg.start, seg.end + 1))
        cursor += seg.length
    out.global_indices = globals_
    remap = {g: i for i, g in enumerate(globals_)}
    for vid, arr in comp.pixel_map.items():
        local = np.full(arr.shape, -1, dtype=np.int64)
        for pixel, index in enumerate(arr.tolist()):
            if index >= 0 and index in remap:
                local[pixel] = remap[index]
        if int((local >= 0).sum()):
            out.pixel_map[vid] = local
    out.notes.append(
        f"Commissioning {out.target_label} on its own: {out.total} of "
        f"{out.source_total} stored pixels, addressed 0-{out.total - 1} for "
        f"this run and judged against the stored composition's own slice.")
    return out


def slice_layout(layout: Optional[dict], comp: "Composition"
                 ) -> Optional[dict]:
    """The stored layout, re-keyed to a slice's local indices. `None` in,
    or a stored layout that does not carry one of this slice's pixels, is
    `None` out — an unmeasured row, never a guessed one."""
    if layout is None or not comp.global_indices:
        return layout
    out = {}
    for local, g in enumerate(comp.global_indices):
        if g not in layout:
            return None
        out[local] = layout[g]
    return out


def _driver_for(device_id: str, substitutes: dict[str, dict],
                virtuals: dict[str, dict]) -> tuple[str, Optional[dict]]:
    """The virtual to drive for one fixture: the substitution the mapping
    run already resolved, else any span virtual that carries that fixture's
    pixels. Deterministic (sorted) so two runs address the same thing."""
    for vid, virtual in sorted(substitutes.items()):
        if any(d == device_id for d, _lo, _hi in _segment_rows(virtual)):
            return vid, virtual
    for vid in sorted(virtuals or {}):
        virtual = virtuals[vid]
        if not emitters_mod._splittable(virtual)[0]:      # noqa: SLF001
            continue
        if any(d == device_id for d, _lo, _hi in _segment_rows(virtual)):
            return vid, virtual
    return "", None


# ── the stored 2-D layout (row 3's ground truth, when there is one) ────────

def stored_layout(mapper_id: str, mapper: dict, total: int,
                  profile: Optional[dict] = None
                  ) -> tuple[Optional[dict[int, tuple[float, float]]], str]:
    """The mapper's stored pixel LAYOUT, or None with the sentence saying
    why there is none.

    Two sources, both stored and neither invented:
      * a DEVICE PROFILE for this virtual (`storage/device_profiles/
        <id>.json`, the shape `crystal-mapper.json` already uses): rows,
        cols and a buffer index per cell.
      * the virtual's own `rows` > 1, which folds its buffer into a matrix.

    AND NOTHING ELSE. His real `tv-mapper` is `mapping: copy` with
    `rows: 1` and no shape map: it stores a pixel ORDER and no geometry at
    all. Deriving a rectangle from "it is wrapped around a television"
    would be precisely the plausible-looking answer this test exists to
    refuse, so the row is reported UNMEASURED with what would make it
    judgeable — and the run's verdict comes out incomplete rather than
    green."""
    if profile:
        rows = int(profile.get("rows") or 0)
        cols = int(profile.get("cols") or 0)
        count = int(profile.get("pixel_count") or (rows * cols))
        if rows > 1 and cols > 0 and count == total:
            return ({i: (((i % cols) + 0.5) / cols, ((i // cols) + 0.5) / rows)
                     for i in range(total)},
                    f"from the stored device profile for {mapper_id} "
                    f"({rows}x{cols})")
        return None, (
            f"the stored device profile for {mapper_id} describes "
            f"{count} pixels in {rows}x{cols}, which is not this "
            f"composition's {total} — there is no layout to fit against.")
    rows = int(((mapper or {}).get("config") or {}).get("rows") or 1)
    if rows > 1 and total % rows == 0:
        cols = total // rows
        return ({i: (((i % cols) + 0.5) / cols, ((i // cols) + 0.5) / rows)
                 for i in range(total)},
                f"from {mapper_id}'s own rows={rows} fold")
    return None, (
        f"{mapper_id} stores a pixel ORDER but no 2-D layout (rows="
        f"{rows}, no device profile), so there is no stored arrangement to "
        f"fit the decode against. Rows 1, 2 and 4's segment membership are "
        f"unaffected. To make this row judgeable, give {mapper_id} a device "
        f"profile with its real rows/cols — the same shape "
        f"storage/device_profiles/crystal-mapper.json already uses.")


def load_profile(virtual_id: str) -> Optional[dict]:
    path = os.path.join(str(config.REPO_ROOT), "storage", "device_profiles",
                        f"{virtual_id}.json")
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


# ── the held-room program ──────────────────────────────────────────────────

def _dark_entry(vid: str) -> SceneDeviceConfig:
    return SceneDeviceConfig(
        target_kind="virtual", target=vid, effect_type=DARK_EFFECT_TYPE,
        params={"color": BLACK},
        # "fixed", never "set": a measuring write must not pick up the
        # room's active colour set — room_mapping's own rule.
        color=SceneColorAssignment(mode="fixed"),
        brightness=0.0, background_brightness=0.0)


class CommissionProgram(flare_preview_hold.PreviewProgram):
    """One program, three named steps, ONE hold.

    Every step writes the COMPLETE state of every in-scope virtual — never
    a delta — so a virtual can never be left carrying the previous
    pattern by an ordering accident. That is `room_mapping.MappingProgram`'s
    own rule, for the same reason.

      dark      every in-scope virtual black. Also the hold scene, so the
                snapshot is taken against it.
      full      every composition pixel lit; everything else black. The
                brightness reference the decode divides by, and the step
                whose ARRIVAL the latency row watches.
      pattern   whatever `set_patterns()` last handed in."""

    steps = ("dark", "full", "pattern")

    def __init__(self, virtual_ids: list[str], composition: Composition,
                 snapshot_virtuals: Optional[list[str]] = None) -> None:
        self.virtual_ids = list(dict.fromkeys(virtual_ids))
        self.composition = composition
        # EVERY virtual this RUN can touch, not only this target's — a
        # per-target run walks several compositions under one activation,
        # and a virtual left out of the snapshot is one `close()` hands
        # back while silently keeping the rest.
        self.snapshot_virtuals = list(dict.fromkeys(
            snapshot_virtuals if snapshot_virtuals is not None
            else composition.virtual_ids))
        self.patterns: dict[str, str] = {}
        self.hold_scene = SceneV2(
            name="· commissioning (dark) ·",
            devices=[_dark_entry(v) for v in self.virtual_ids])

    def set_patterns(self, patterns: dict[str, str]) -> None:
        self.patterns = dict(patterns)

    def full_patterns(self) -> dict[str, str]:
        return {vid: "".join("1" if i >= 0 else "0" for i in arr)
                for vid, arr in self.composition.pixel_map.items()}

    def extra_snapshot_writes(self, intensity: float) -> list[dict]:
        # Every virtual this program can touch has to enter the snapshot, or
        # close() hands some of them back and silently keeps the rest.
        return [{"virtual_id": vid} for vid in self.snapshot_virtuals
                if vid not in set(self.virtual_ids)]

    def _writes(self, patterns: dict[str, str]) -> list[dict]:
        out = []
        for vid in dict.fromkeys(list(self.virtual_ids) + sorted(patterns)):
            pattern = patterns.get(vid)
            if pattern:
                out.append({"virtual_id": vid,
                            "effect_type": PATTERN_EFFECT_TYPE,
                            "config": {"color": WHITE, "pattern": pattern,
                                       "brightness": 1.0,
                                       "background_brightness": 0.0}})
            else:
                out.append({"virtual_id": vid,
                            "effect_type": DARK_EFFECT_TYPE,
                            "config": {"color": BLACK, "brightness": 0.0,
                                       "background_brightness": 0.0}})
        return out

    async def execute(self, step: str, ctx) -> dict:
        if step == "dark":
            patterns: dict[str, str] = {}
        elif step == "full":
            patterns = self.full_patterns()
        elif step == "pattern":
            patterns = self.patterns
        else:
            raise ValueError(f"unknown commissioning step: {step!r}")
        await ctx.apply_scene(writes=self._writes(patterns),
                              transition_ms=WRITE_TRANSITION_MS)
        return {"result": step, "lit_virtuals": sorted(patterns)}


# ── the run ────────────────────────────────────────────────────────────────

@dataclass
class Capture:
    label: str
    frames: int
    at_s: float


@dataclass
class RunResult:
    mapper_id: str
    ok: bool
    reason: str = ""
    refusal: str = ""
    pose_id: str = ""
    seconds: float = 0.0
    repeats: int = 0
    composition: dict = field(default_factory=dict)
    layout_note: str = ""
    decodes: list[dict] = field(default_factory=list)
    agreement: dict = field(default_factory=dict)
    table: dict = field(default_factory=dict)
    captures: list[dict] = field(default_factory=list)
    #: THE CONTAMINATION WITNESS's verdict over this pass's WHOLE span
    #: (spectra/services/witness.py). Empty when no witness is wired, which
    #: is NOT a clean claim — see the note where it is filled in.
    witness: dict = field(default_factory=dict)
    #: The imaged extent of the composition, from the reference pair alone
    #: (`gray_code.resolution_report`) — carried whether the run went on or
    #: refused, because "how much margin did the pose have" is worth as
    #: much on a green run as on a refused one.
    resolution: dict = field(default_factory=dict)
    #: WHETHER THE ROOM'S OWN LIGHT HELD STILL across the stack
    #: (`ambient_stability.AmbientTrack`) — carried on a green run as well
    #: as a refused one, for the same reason the resolution report is: "how
    #: much did the light move while you were reading" is worth as much
    #: when the answer is "almost nothing".
    ambient: dict = field(default_factory=dict)
    #: WHAT THIS RUN COMMISSIONED, one entry per target, each with its own
    #: composition slice, its own resolution report, its own decodes and its
    #: OWN judged copy of the frozen table. Empty for a whole-composition
    #: run, whose single result is the top-level one — so nothing that
    #: already reads this shape moves.
    targets: list[dict] = field(default_factory=list)
    #: the target specs this run walked, in order, before any of them ran.
    target_specs: list[str] = field(default_factory=list)
    #: WHAT THE CAMERA WAS ASKED FOR AND WHAT IT GAVE — the read frame size
    #: requested, the rung that actually arrived (a client whose camera
    #: cannot reach the request downgrades honestly), the source image size
    #: it came from, the manual levers asked for and read back, and the
    #: capture window this run used. A decode is only as good as the frame
    #: it was read from, so the frame is part of the record.
    camera: dict = field(default_factory=dict)
    #: THE DELIVERED STREAM'S OWN LAG, measured at this read's frame size
    #: before the first picture, and the settle it bought
    #: (`_measure_lag`). `{"supported": False}` for a session that has no
    #: frames ring to measure from — which is NOT a clean claim, the same
    #: "did not say" distinction `stream_lag.measure` draws. Recorded on the
    #: result for the same reason the exposure ceiling below is: a decode is
    #: only as good as the schedule it was read on, and a stored reading
    #: that cannot say how far behind the room its camera was cannot be
    #: compared with the next one.
    stream_lag: dict = field(default_factory=dict)
    #: THE SHORT-EXPOSURE CEILING this run was held to
    #: (`short_exposure.Ceiling.as_dict`) — the longest integration time it
    #: was allowed to command, the frame rate that bound was derived from,
    #: and whether the camera itself reported that rate or it was assumed.
    #: Recorded on the RESULT rather than only in a note because a decode is
    #: only as good as the regime it was read in, and a stored result that
    #: cannot say which regime it used cannot be compared with the next one.
    exposure_ceiling: dict = field(default_factory=dict)
    problems: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    at: float = field(default_factory=time.time)

    @property
    def verdict(self) -> str:
        return str(self.table.get("verdict") or ("refused" if not self.ok else ""))

    def as_dict(self) -> dict:
        return {"mapper_id": self.mapper_id, "ok": self.ok,
                "reason": self.reason, "refusal": self.refusal,
                "verdict": self.verdict, "pose_id": self.pose_id,
                "seconds": round(self.seconds, 2), "repeats": self.repeats,
                "composition": self.composition,
                "layout_note": self.layout_note,
                "decodes": self.decodes, "agreement": self.agreement,
                "table": self.table, "captures": self.captures,
                "exposure_ceiling": dict(self.exposure_ceiling),
                "stream_lag": dict(self.stream_lag),
                "resolution": self.resolution, "ambient": self.ambient,
                "witness": self.witness,
                "targets": self.targets,
                "target_specs": self.target_specs, "camera": self.camera,
                "problems": self.problems, "notes": self.notes,
                "at": self.at}


async def _capture(deps: room_mapping.RunDeps, program: CommissionProgram,
                   step: str, label: str, result: RunResult, *,
                   watch_arrival: bool = False,
                   capture_s: float = CAPTURE_S,
                   settle_s: float = SETTLE_S,
                   max_duration_s: Optional[float] = None
                   ) -> tuple[Optional[np.ndarray], list, float]:
    """One capture: land the step, let it settle, average a window of
    full-resolution frames. Returns (average, timed frames, write time).

    `watch_arrival` collects frames FROM THE WRITE rather than after the
    settle — the only way to see WHEN each fixture's light appeared, which
    is what row 5 measures. The average still comes from the settled tail,
    so the reference frame it produces is identical either way: watching
    the arrival costs frames, never accuracy.

    `settle_s` IS THE WHOLE OF THE 2026-12-25 FIX and defaults to the
    shipped `SETTLE_S`, so a caller that passes nothing behaves exactly as
    every caller did before: a run widens it by the lag it MEASURED
    (`_measure_lag`) rather than by a number anybody chose. It is used
    identically on both branches — a watched capture's settled tail is the
    same tail — so the reference pair cannot end up on a different schedule
    from the stack it is differenced against."""
    sess = deps.session
    held = await deps.open_hold(program, 1.0, step=step,
                                heartbeat_timeout_s=HOLD_HEARTBEAT_S,
                                max_duration_s=max_duration_s)
    if not (held or {}).get("held"):
        raise HoldRefused(mapping_refusals.hold_refusal(
            str((held or {}).get("reason") or "no writes")))
    write_at = deps.clock()
    if watch_arrival:
        timed = await sess.gather_full(settle_s + capture_s,
                                       min_frames=MIN_FRAMES)
        settled = [t for t in timed if t.at_s >= write_at + settle_s]
    else:
        await deps.sleep(settle_s)
        timed = await sess.gather_full(capture_s, min_frames=MIN_FRAMES)
        settled = timed
    result.captures.append({"label": label, "frames": len(settled),
                            "watched": len(timed),
                            "capture_s": round(capture_s, 3),
                            "settle_s": round(settle_s, 3),
                            "at_s": round(write_at, 3)})
    if len(settled) < MIN_FRAMES:
        return None, timed, write_at
    stack = np.stack([t.frame.astype(np.float64) for t in settled], axis=0)
    return stack.mean(axis=0), timed, write_at


def pass_ceiling_s(captures: int, capture_s: float = CAPTURE_S) -> float:
    """HOW LONG ONE PASS MAY HOLD THE ROOM, derived the same way a mapping
    run's is (`room_mapping.run_ceiling_s`: the estimate x its 1.5 margin,
    floored at the preview's own three minutes, capped at fifteen).

    DERIVED FROM THE WORST CASE, not from the lag actually measured, and
    that is forced rather than lazy: the hold reads its ceiling on its FIRST
    open (`flare_preview_hold.open_program_hold`) and the first open of a
    pass is the lag PROBE's own dark step — before there is a measurement
    to ask. So the number assumes every capture pays `WIDEST_SETTLE_S`, which
    is the longest wait a run can reach before it refuses instead.

    WHY A RUN NOW DECLARES ONE AT ALL, where before 2026-12-25 it took the
    preview's unchanged 180 s default: at a lag on the refusal bound one
    sconce is ~128 s and his whole tv-mapper composition ~169 s, so the
    default stopped being comfortably clear of the longest legitimate pass
    — and a ceiling that fires mid-stack drops his room with the pattern
    lamp still on it."""
    return room_mapping.run_ceiling_s(
        LAG_PROBE_S + max(0, int(captures)) * (WIDEST_SETTLE_S + capture_s))


async def _measure_lag(deps: room_mapping.RunDeps, program: CommissionProgram,
                       result: RunResult, *, max_duration_s: float) -> float:
    """HOW FAR BEHIND THE ROOM THIS CAMERA'S DELIVERED STREAM IS, measured
    ONCE per run at THIS READ'S OWN FRAME SIZE, and the settle it buys.

    THE DEFECT (House, HOUS-372-8, 2026-12-25). `_capture` waited a fixed
    `SETTLE_S` before every picture. This camera's stream is often 1.1-1.5 s
    behind the room, so the dark reference still showed the previous pattern
    and each "full" capture was mostly frames of the step before — and the
    run COMPLETED, storing a confident wrong answer. Sep 24's two sconce
    readings are what that looks like in the record: verdict `fail`, 19 of
    88 and 10 of 88 pixels seen, and "full" pictures that multiply out to
    one lit frame in four.

    AT THIS READ'S OWN SIZE, which is the half the lever self-test cannot
    supply: that test measures at the map's 320x180 and this read runs at
    `READ_PROFILE`, and the frame size is part of what the lag IS — a
    320x180 answer does not describe a 1080p read; the kiosk's own field
    record measured 1.4-2.1 s at 1920x1080
    (`data/kiosk-exposure-lever-no-response/report.md`). So it is measured
    here, after the frame size has been negotiated, off the frames that
    actually arrived at it (`stream_lag.measure` carries how).

    BEFORE THE FIRST PICTURE OF THE STACK, not at the `full` step that
    already watches an arrival: the dark and full references are what the
    resolution report, the ambient track and every later difference are
    taken against, so a lag learned after them would already have corrupted
    the pair.

    AND INSIDE THE PASS'S OWN HOLD. Releasing the room between measuring
    the lag and reading on it would let the show's own light back in, and
    the number would then describe a room the stack was not read in.

    THE DARK PRE-ROLL IS THE REFUSAL BOUND, not `SETTLE_S`, and this is the
    one place this run needs more patience than the lever self-test: the
    BASELINE must not be read while the delivered stream still shows
    whatever was lit before the probe, and the longest lag this protocol
    accepts is exactly how long that can last.

    Returns the settle every capture of this run will wait. Raises
    `RunAborted` when the run was stopped while it was measuring,
    `StreamLagRefused` when there is no number or it is past the bound, and
    `HoldRefused` when the room would not be held at all. EVERY ONE of
    those leaves through `_run_target`'s own release — the probe opens the
    pass's hold, and the per-pass `finally` that would close it belongs to
    a loop a raising probe never reaches."""
    sess = deps.session
    lag, supported, had_signal, held = await stream_lag.measure(
        program, deps, dark_step="dark", lit_step="full",
        dark_settle_s=capture_settings.STREAM_LAG_REFUSAL_S,
        heartbeat_timeout_s=HOLD_HEARTBEAT_S,
        max_duration_s=max_duration_s)
    # A STOP WINS OVER EVERY OTHER READING OF THIS CALL, and it is asked
    # first for that reason: `measure` returns "no number" for a stop and
    # for a lamp that never lit alike, and only `run_abort` tells them
    # apart. Without this the run went on writing to a room the night had
    # already handed back — see `stream_lag.measure`'s own note.
    if sess.run_abort:
        raise RunAborted(sess.run_abort)
    if not supported:
        # NOT A CLEAN CLAIM, and it says so rather than reporting a zero:
        # this session has no frames ring to measure from, which only a test
        # double built before the measurement existed does. Unwidened, which
        # is byte-identical to every run before 2026-12-25.
        result.stream_lag = {"supported": False}
        return SETTLE_S
    if not held:
        raise HoldRefused(mapping_refusals.hold_refusal("no writes"))
    measured = lag is not None
    result.stream_lag = {
        "supported": True, "measured": measured,
        "lag_s": round(float(lag), 3) if measured else None,
        "had_signal": bool(had_signal),
        "bound_s": capture_settings.STREAM_LAG_REFUSAL_S,
        "settle_s": SETTLE_S}
    if not measured or float(lag) > capture_settings.STREAM_LAG_REFUSAL_S:
        raise StreamLagRefused(mapping_refusals.commission_stream_lag(
            lag, measured=measured))
    settle = capture_settings.widen_settle(SETTLE_S, float(lag))
    result.stream_lag["settle_s"] = round(settle, 3)
    if settle > SETTLE_S:
        result.notes.append(
            f"This camera's delivered stream is {float(lag):g}s behind the "
            f"room at this read's own frame size, so every picture of this "
            f"run waited {settle:g}s rather than the shipped {SETTLE_S:g}s "
            f"to absorb it — {settle - SETTLE_S:.3g}s more darkness per "
            f"picture, which is what a reading of the right scene costs "
            f"here. On the shipped schedule this stack would have "
            f"differenced pictures of DIFFERENT scenes and still "
            f"completed.")
    return settle


class StreamLagRefused(Exception):
    """The delivered stream is too far behind the room for this protocol's
    settles to absorb, or its lag could not be measured at all — already
    worded (`mapping_refusals.commission_stream_lag`). A refusal, never a
    verdict: nothing is read and nothing is judged."""


class HoldRefused(Exception):
    """The room could not be held for a capture — already worded."""


class CameraRefused(Exception):
    """The camera would not read at the size, integration time or gain this
    run needs — already worded (`mapping_refusals.upscaled_frame` /
    `frame_size_not_adopted` / `manual_camera_unavailable`). Raised rather
    than returned so it leaves through the run's own `finally`."""


async def _one_pass(deps: room_mapping.RunDeps, program: CommissionProgram,
                    composition: Composition, result: RunResult,
                    label: str, capture_s: float = CAPTURE_S,
                    settle_s: float = SETTLE_S,
                    max_duration_s: Optional[float] = None
                    ) -> tuple[Optional[gray_code.Decode], dict]:
    """ONE full gray-code stack in ONE continuous hold: dark, full, every
    bit and its inverse, and a CLOSING DARK. The hold is closed by the
    caller's `finally` — never here, because a pass that raises must not
    leave the room dark for the next one.

    TWO GATES SIT INSIDE THIS LOOP, both refusing rather than judging, and
    both placed as early as their own measurement allows:

      RESOLUTION  two captures in, from the reference pair alone — can this
                  camera tell this target's pixels apart at all
                  (`gray_code.resolution_report`).
      AMBIENT     from that same pair onward, on every capture — did the
                  room's own light hold still while the stack was being
                  read (`ambient_stability`). It refuses on the FIRST
                  capture that breaks the bound rather than spending the
                  rest of the room's dark time to reach a verdict about the
                  weather, and the closing dark is the one reading in the
                  stack with no lamp in it to argue about.

    A stack either gate refuses is never judged: no decode is handed to the
    frozen table and no row of it is computed."""
    sess = deps.session
    total = composition.total
    bits = gray_code.bits_needed(total)

    dark, _, _ = await _capture(deps, program, "dark", f"{label}/dark", result,
                                capture_s=capture_s, settle_s=settle_s,
                                max_duration_s=max_duration_s)
    if sess.run_abort:
        raise RunAborted(sess.run_abort)
    full, full_timed, full_at = await _capture(
        deps, program, "full", f"{label}/full", result, watch_arrival=True,
        capture_s=capture_s, settle_s=settle_s,
        max_duration_s=max_duration_s)
    if dark is None or full is None:
        raise NotEnoughFrames(
            f"not enough frames arrived for the {label} reference captures "
            f"(each needs {MIN_FRAMES}) — is the camera running and the "
            f"phone still connected?")
    latency = _latency_from_step(dark, full_timed, full_at)

    # CAN THIS CAMERA RESOLVE THIS COMPOSITION AT ALL — asked here, two
    # captures in, because the answer needs only the reference pair and
    # because the alternative is spending the room's dark time to produce a
    # verdict about his hardware that is really about the pose. See
    # `gray_code.MIN_CAMERA_PX_PER_INDEX`.
    report = gray_code.resolution_report(dark, full, total=total)
    result.resolution = report
    if not report["resolvable"]:
        # TWO STATES REFUSE HERE, and the sentence says which: IMPOSSIBLE
        # (below the Nyquist bar — nothing can be decoded) and MARGINAL
        # (above it, inside the safety margin — a decode would succeed and
        # be WRONG). See `gray_code.RESOLUTION_SAFETY_FACTOR`.
        raise CameraCannotResolve(mapping_refusals.unresolvable_composition(
            report, int(full.shape[1]), int(full.shape[0]),
            target_label=composition.target_label))

    # THE AMBIENT GATE, opened on the same reference pair the resolution
    # report was taken from. EVERY capture from here on is measured; only
    # the two lamp-free comparisons are GATED — each inverse against its
    # own pattern (complementary halves, so the fixture cancels) and the
    # closing dark against this opening one. See `ambient_stability` for
    # why a lamp-on capture's distance from the dark cannot be judged.
    track = ambient_stability.AmbientTrack.open(dark, full)
    result.ambient = track.as_dict()
    if track.note:
        result.problems.append(
            f"the ambient could not be checked on {label}: {track.note}")

    def _gate(reading, stage: str, stack=None) -> None:
        """REFUSE ON THE FIRST CAPTURE THAT BREAKS THE BOUND — the whole
        check-before-the-cost point. A stack refused here is never judged:
        the caller turns this into a target-level refusal, and no row of
        the frozen table is computed from it."""
        result.ambient = track.as_dict()
        if not reading.exceeded:
            return
        signature = None
        if stack:
            # A WHOLE STACK HAPPENS TO EXIST (the gate broke at the closing
            # dark), so the decode's own out-of-range pixels can CONFIRM
            # what the frames already measured. Computed for the sentence
            # only — nothing is judged from it.
            try:
                signature = gray_code.confident_wrong_signature(
                    gray_code.decode_stack(dark, full, stack, total=total))
            except Exception:                          # noqa: BLE001
                signature = None
        raise AmbientDrifted(mapping_refusals.ambient_drift(
            track.as_dict(), target_label=composition.target_label,
            stage=stage, signature=signature))

    # The full reference is MEASURED and reported, never gated: it carries
    # the fixture's own spill as well as the room. See `ambient_stability`.
    track.observe(f"{label}/full", full)
    result.ambient = track.as_dict()

    pairs = []
    for bit in range(bits):
        pattern_reading = None
        for invert in (False, True):
            patterns = {
                vid: gray_code.pattern_string(arr, bit, invert=invert)
                for vid, arr in composition.pixel_map.items()}
            program.set_patterns(patterns)
            step_label = f"{label}/bit{bit}{'-inv' if invert else ''}"
            frame, _, _ = await _capture(
                deps, program, "pattern", step_label, result,
                capture_s=capture_s, settle_s=settle_s,
                max_duration_s=max_duration_s)
            if sess.run_abort:
                raise RunAborted(sess.run_abort)
            if frame is None:
                raise NotEnoughFrames(
                    f"not enough frames arrived for {label} bit {bit}"
                    f"{' (inverse)' if invert else ''} — the stack cannot be "
                    f"decoded with a capture missing.")
            reading = track.observe(step_label, frame,
                                    pair_with=pattern_reading)
            _gate(reading, step_label)
            if invert:
                pairs[-1] = (pairs[-1][0], frame)
            else:
                pattern_reading = reading
                pairs.append((frame, None))

    # THE CLOSING DARK: one more capture with the composition off, so the
    # stack ends on a measurement of the room ALONE — the same question the
    # opening dark answered, with no lamp in it to argue about. It costs
    # about a second and a half of a thirty-five second pass, and it is the
    # only reading in the stack that cannot be explained away as spill.
    # `capture_s` MATTERS HERE: the two dark references are compared against
    # each other, so they must be averaged over the same window or the
    # comparison measures the run's own settings instead of the room.
    end_dark, _, _ = await _capture(deps, program, "dark",
                                    f"{label}/dark-end", result,
                                    capture_s=capture_s, settle_s=settle_s,
                                    max_duration_s=max_duration_s)
    if sess.run_abort:
        raise RunAborted(sess.run_abort)
    if end_dark is not None:
        _gate(track.observe(f"{label}/dark-end", end_dark, lamp_free=True),
              f"{label}/dark-end", stack=pairs)
    else:
        result.problems.append(
            f"the closing dark reference of {label} arrived short of frames, "
            f"so the stack ends without a lamp-free ambient reading — the "
            f"per-capture readings still stand.")

    decode = gray_code.decode_stack(dark, full, pairs, total=total)
    return decode, latency


class AmbientDrifted(Exception):
    """The room's own light moved while this stack was being read — already
    worded (`mapping_refusals.ambient_drift`). A refusal, never a verdict:
    nothing from this stack is judged."""


class CameraCannotResolve(Exception):
    """The composition images into too few camera pixels to be read back —
    already worded (`mapping_refusals.unresolvable_composition`)."""


class RunAborted(Exception):
    """The session ended the run (camera lock lost, phone gone) — the
    session's own sentence is the message."""


class NotEnoughFrames(Exception):
    """A capture did not receive enough frames to average."""


def _latency_from_step(dark: np.ndarray, timed: list, write_at: float) -> dict:
    """When the light actually arrived, per FRAME, plus the cadence that
    bounds how well that can be known.

    The per-device split needs the decode (which comes later), so this
    keeps the raw material — each frame's time and its mean brightness
    ABOVE the dark reference, per camera pixel — and
    `_device_latencies` reduces it once the decode says which pixels
    belong to which fixture."""
    if len(timed) < 2:
        return {"resolution_ms": 1e9, "frames": len(timed),
                "write_at": write_at, "times": [], "stack": None, "dark": None}
    times = [float(t.at_s) for t in timed]
    gaps = np.diff(times)
    # kept as the bytes that arrived (never a float copy of the whole
    # window): a fast camera can put hundreds of frames in this window, and
    # only the handful of camera pixels belonging to each fixture are ever
    # differenced — see `_device_latencies`.
    return {"resolution_ms": float(np.median(gaps) * 1000.0),
            "frames": len(timed), "write_at": float(write_at),
            "times": times,
            "stack": np.stack([t.frame for t in timed], axis=0),
            "dark": np.asarray(dark, dtype=np.float64).reshape(-1)}


def _device_latencies(latency: dict, decode: gray_code.Decode,
                      composition: Composition) -> dict[str, float]:
    """Each fixture's own arrival, in ms after the write, from the same
    step the references were taken on.

    The crossing is the half-way point between that fixture's dark level
    and its settled level, linearly interpolated between the two frames
    that straddle it. Interpolation cannot beat the frame cadence for a
    step this sharp, which is exactly why the row reports
    `resolution_ms` and refuses to be judged when the cadence is coarser
    than the tolerance."""
    stack = latency.get("stack")
    if stack is None or not latency.get("times"):
        return {}
    times = latency["times"]
    write_at = latency["write_at"]
    flat = stack.reshape(len(times), -1)
    dark = latency["dark"]
    out: dict[str, float] = {}
    for device in composition.devices:
        wanted = set(composition.indices_for_device(device))
        pixels = np.flatnonzero(np.isin(decode.index_map, list(wanted)))
        if pixels.size < 8:
            continue
        trace = (flat[:, pixels].astype(np.float64)
                 - dark[pixels]).mean(axis=1)
        settled = float(np.median(trace[-max(1, len(trace) // 5):]))
        if settled <= 0:
            continue                     # this fixture never lit at all
        half = 0.5 * settled
        crossed = np.flatnonzero(trace >= half)
        if not crossed.size:
            continue
        k = int(crossed[0])
        if k == 0:
            # ALREADY LIT IN THE FIRST FRAME AFTER THE WRITE. Reported as
            # that frame's own time rather than dropped: at this cadence
            # "arrived within one frame" IS the measurement, and dropping
            # the fastest fixture would silently remove the reference every
            # other device is compared against.
            t = times[0]
        else:
            span = trace[k] - trace[k - 1]
            frac = 0.0 if span <= 0 else (half - trace[k - 1]) / span
            t = times[k - 1] + frac * (times[k] - times[k - 1])
        out[device] = (t - write_at) * 1000.0
    return out


def instrument_latencies() -> dict[str, float]:
    """The PER-DEVICE instrument's own reading for each fixture, from its
    stored measurement log — row 5's ground truth. Read through
    `device_equalization`, never re-derived: that module already owns
    subtracting back out the delay EACH RUN was taken under (stamped on the
    record by av_sync_session off fx/device_timing.py, not today's delay),
    and a second copy of that arithmetic is how two instruments start
    disagreeing for a reason neither of them measured."""
    from spectra.services import av_sync_session, device_equalization
    try:
        from spectra.services import device_settings
        offsets = device_settings.resolve_offsets()
    except Exception:                                  # noqa: BLE001
        offsets = {}
    records = av_sync_session.load_measurements()
    return {m.device_id: m.intrinsic_ms
            for m in device_equalization.per_device_measurements(records, offsets)}


async def _run_target(deps: room_mapping.RunDeps, scope: list[str],
                      full: Composition, spec: str, layout: Optional[dict],
                      layout_note: str, result: RunResult, repeats: int,
                      instrument: dict[str, float],
                      capture_s: float = CAPTURE_S) -> dict:
    """ONE TARGET: its own composition slice, its own gray-code stack (or
    two), its own resolution report, and its own judged copy of the frozen
    table.

    Raises only what ends the WHOLE run — an aborted session, a refused
    hold, an ownership loss. A target that cannot be READ (the camera
    cannot resolve it; a capture arrived short of frames) comes back as an
    entry saying so, and the run carries on to the next one: that is the
    whole point of splitting the run, and the aggregate makes the
    unmeasured piece loud rather than dropping it."""
    try:
        comp = slice_composition(full, spec)
    except CompositionRefused as exc:
        return {"target": spec, "label": spec, "ok": False,
                "reason": str(exc), "refusal": "composition",
                "composition": {}, "resolution": {}, "ambient": {},
                "decodes": [], "agreement": {}, "table": None}

    label = comp.target_label or comp.mapper_id
    entry = {"target": spec, "label": label, "ok": False, "reason": "",
             "refusal": "", "composition": comp.as_dict(),
             "resolution": {}, "ambient": {}, "decodes": [], "agreement": {},
             "table": None, "layout_note": layout_note, "notes": []}

    program = CommissionProgram(scope, comp,
                                snapshot_virtuals=full.virtual_ids)
    sub = RunResult(mapper_id=full.mapper_id, ok=False)   # this target's own
    decodes: list[gray_code.Decode] = []
    reports: list[dict] = []
    ambients: list[dict] = []
    latency_by_device: dict[str, float] = {}
    resolution_ms = 1e9
    # THIS PASS'S HOLD CEILING, and the probe's own first open is what hands
    # it over — see `pass_ceiling_s` for why it is the worst case.
    ceiling = pass_ceiling_s(3 + 2 * gray_code.bits_needed(comp.total),
                             capture_s)
    try:
        # THE STREAM'S OWN LAG, MEASURED ONCE PER RUN, before the first
        # picture of the first target and reused by every target and repeat
        # after it: what it measures is a property of this camera's HELD
        # STREAM, not of the lamp that happened to step for it, and a second
        # probe per sconce would spend the room's dark time to re-learn the
        # same fact. `_measure_lag` carries the whole argument.
        if not result.stream_lag:
            try:
                settle_s = await _measure_lag(deps, program, result,
                                              max_duration_s=ceiling)
            except BaseException:
                # THE PROBE OPENED THIS PASS'S HOLD and the per-pass
                # `finally` that would close it is inside a loop this never
                # entered, so this is the one place that owes the room its
                # release. ANY exception, not a named few: a stop
                # (`RunAborted`), a refusal (`StreamLagRefused`), a room
                # that would not be held, a cancellation, and an
                # unexpected error all leave his room dark under the
                # pattern lamp until the sweep otherwise — which is what
                # the shape before 2026-12-26 did for everything except
                # the one refusal it named.
                try:
                    await deps.close_hold()
                except Exception:                      # noqa: BLE001
                    logger.warning(
                        "commissioning: releasing the hold after the lag "
                        "measurement failed; the hold sweep owns it from "
                        "here", exc_info=True)
                raise
        else:
            settle_s = float(result.stream_lag.get("settle_s") or SETTLE_S)
        for pass_no in range(repeats):
            # A whole-composition run keeps its original capture labels
            # exactly ("run1/dark"), so nothing already reading them moves;
            # a target prefixes its own name, which is what makes a
            # multi-target capture list readable.
            prefix = f"{comp.target_label}/" if comp.target_label else ""
            pass_label = f"{prefix}run{pass_no + 1}"
            sub.resolution = {}
            sub.ambient = {}
            try:
                decode, latency = await _one_pass(
                    deps, program, comp, sub, pass_label, capture_s,
                    settle_s=settle_s, max_duration_s=ceiling)
            finally:
                # ONE CONTINUOUS HOLD PER PASS, released before the next one
                # opens — and released whatever happened inside it.
                try:
                    await deps.close_hold()
                except Exception:                      # noqa: BLE001
                    logger.warning("commissioning: releasing the hold after "
                                   "%s failed; the hold sweep owns it from "
                                   "here", pass_label, exc_info=True)
                if sub.ambient:
                    ambients.append(sub.ambient)
                    result.ambient = sub.ambient
                if sub.resolution:
                    reports.append(sub.resolution)
                    # THE POSE'S MARGIN TRAVELS EVEN WHEN THE RUN DIES ABOVE
                    # US. `_run_target` does not return on an abort or a
                    # refused hold, so publishing it here is the only way
                    # "carried whether the run went on or refused" stays
                    # true of `RunResult.resolution`.
                    result.resolution = sub.resolution
            if decode is not None:
                decodes.append(decode)
                if not latency_by_device:
                    latency_by_device = _device_latencies(latency, decode,
                                                          comp)
                    resolution_ms = float(latency.get("resolution_ms", 1e9))
    except (CameraCannotResolve, NotEnoughFrames, AmbientDrifted) as exc:
        entry["reason"] = str(exc)
        entry["refusal"] = ("resolution"
                            if isinstance(exc, CameraCannotResolve)
                            else "ambient" if isinstance(exc, AmbientDrifted)
                            else "frames")
    finally:
        result.captures.extend(sub.captures)
        # THE AMBIENT READING TRAVELS LIKE THE POSE'S MARGIN DOES, and for
        # the same reason: it belongs to the pass that produced the accepted
        # decode, and it is worth carrying on a green run too.
        entry["ambient"] = ambients[0] if ambients else {}
        # THE REPORT THAT BELONGS TO THE ACCEPTED DECODE is the FIRST pass's,
        # never a later repeat's: publishing a second pass's margin beside a
        # table judged from the first would describe the wrong pose.
        entry["resolution"] = reports[0] if reports else {}

    if not decodes:
        if not entry["reason"]:
            entry["reason"] = ("no capture stack was decoded — see the "
                               "problems for why")
        return entry

    if entry["refusal"]:
        # AN EARLIER PASS DECODED AND A LATER REPEAT DID NOT. The judged
        # table belongs to the pass that worked, so this is a NOTE about a
        # missing repeat — never a refusal sitting next to an accepted
        # answer, which is the exact shape the marginal boundary exists to
        # keep out of the record.
        entry["notes"].append(
            f"a later repeat of this target did not complete: "
            f"{entry['reason']}")
        entry["reason"], entry["refusal"] = "", ""

    entry["decodes"] = [d.as_dict() for d in decodes]
    if len(decodes) > 1:
        entry["agreement"] = gray_code.agreement(decodes[0], decodes[1])
    entry["table"] = compare.judge(
        decodes[0], comp.segments, slice_layout(layout, comp), layout_note,
        latency_measured=latency_by_device, latency_instrument=instrument,
        latency_resolution_ms=resolution_ms)
    # THE GATE MUST NOT ABSORB A FAILURE IT DID NOT MEASURE. When the
    # ambient held still and the confident-wrong signature is here anyway,
    # the frozen table's own verdict stands exactly as it did before this
    # gate existed — and the note says the ambient has been RULED OUT
    # rather than leaving the reader to wonder whether it was checked.
    signature = gray_code.confident_wrong_signature(decodes[0])
    entry["signature"] = signature
    ambient = entry.get("ambient") or {}
    if signature.get("present") and ambient.get("measurable") \
            and not ambient.get("exceeded"):
        entry["notes"].append(
            f"{signature['out_of_range_pixels']} camera pixels decoded "
            f"confidently to positions this target does not have, which "
            f"means two shots of the stack were of different scenes — and "
            f"it was NOT the room's light, which was measured steady to "
            f"{ambient.get('max_drift')} grey levels against a "
            f"{ambient.get('bound')} bound across every shot. This is the "
            f"instrument's own fail, unchanged.")
    entry["ok"] = True
    return entry


async def _judge_contamination(deps: room_mapping.RunDeps, result: RunResult,
                               start_ts: float, end_ts: float) -> None:
    """ASK THE HOUSE WHETHER IT MOVED WHILE THIS PASS WAS RUNNING.

    WHY THIS IS ONE QUESTION OVER THE WHOLE SPAN, where a MAP asks per
    capture: a gray-code pass is ONE measurement. Its ~22 captures are a
    stack read against one dark and one full reference, and a house light
    landing anywhere in it corrupts the decode rather than one row of it.
    There is nothing smaller to indict, and nothing smaller to re-take.

    AND WHY IT DOES NOT RE-TAKE: re-taking a commissioning pass IS a whole
    new pass, which is exactly what `repeat` already is and what the
    operator already decides. So this RECORDS and NAMES, and the naming is
    the point: a judged ground-truth table that had silently absorbed a
    house light would be a confident wrong answer, which is the one outcome
    `gray_code.RESOLUTION_SAFETY_FACTOR` and the frozen table both exist to
    refuse. It does not touch `ok` or any of the five pre-registered
    tolerances — the contamination is a fact about the INSTRUMENT's
    conditions, like the exposure lock, not a row of the table.

    An unavailable witness MARKS and never claims: the pass is kept and no
    clean claim is made for it (River's rule, and `night_exit`'s DARK vs
    UNKNOWN distinction one subsystem over)."""
    from spectra.services import witness as witness_mod

    if deps.witness_sweep is None or end_ts <= start_ts:
        return
    try:
        rows, tokens = await deps.witness_sweep(start_ts, end_ts)
    except Exception:                                  # noqa: BLE001
        logger.exception("commissioning: the contamination witness could not "
                         "be asked — the pass is kept and unclaimed")
        return
    verdict = witness_mod.judge(rows, tokens, start_ts, end_ts)
    result.witness = verdict.as_dict()
    if verdict.contaminated:
        result.problems.append(
            "THE HOUSE CHANGED LIGHT DURING THIS PASS, so its decode cannot "
            "be claimed clean: " + verdict.detail.replace(
                "so it is discarded and taken again.",
                "and a gray-code stack is one measurement, not a row that "
                "can be retaken on its own. Run it again when the house is "
                "settled."))


async def run_commission(mapper_id: str, deps: room_mapping.RunDeps, *,
                         repeat: int = 1,
                         layout: Optional[dict] = None,
                         instrument: Optional[dict[str, float]] = None,
                         targets: Optional[list[str]] = None,
                         camera: Optional["capture_settings.CameraRequest"] = None
                         ) -> RunResult:
    """The whole test: resolve the composition, gray-code it (once, or
    twice back to back), and judge the frozen table.

    PER TARGET SINCE 2026-09-01, on the captain's ruling — `targets` names
    what to commission: nothing (the whole stitched composition, this
    module's original behaviour), `["fixtures"]` (one run per fixture,
    which is his default shape), `["segments"]`, or explicit
    `"device:<id>"` / `"segment:<n>"` specs. Every target is judged by the
    SAME frozen table against the stored composition's own slice of ground
    truth, and `commission_compare.aggregate` folds the set back into one
    table of the same five rows. See `slice_composition` for why the
    re-addressing is the whole point and `gray_code.
    RESOLUTION_SAFETY_FACTOR` for why a marginal target refuses rather than
    producing a plausible wrong answer.

    REFUSES BEFORE TOUCHING A LIGHT when the camera is not locked, when
    SPECTRA is not driving the lights (the pattern lamp is an effect inside
    this process, and the external LedFX service has never heard of it), or
    when the composition cannot be addressed as stored. Nothing is written
    and nothing is stored on any of those paths.

    NOTE that the last of those is checked against the WHOLE stored
    composition even for a per-target run, deliberately: `resolve_composition`
    refuses when any segment cannot be driven, and keeping that check whole
    is what stops a partial configuration quietly shrinking the denominator
    row 1 is judged on. A target then slices what resolved.

    AND REFUSES TWO CAPTURES INTO EACH TARGET — the one refusal that cannot
    be made beforehand, because it is a fact about the pose and only the
    camera knows it — when that target images into too few camera pixels to
    be read back safely. On a per-target run that refusal ends the TARGET,
    not the run: the next fixture is a different question and gets asked.

    THE CAMERA IS ASKED FOR THE READ FRAME SIZE, AND OPTIONALLY FOR MANUAL
    LEVERS, before any of that (2026-09-01). `camera` is this run's request
    — `capture_settings.CameraRequest`; None means "the frame size this
    read needs, and nothing else", which is the shipped behaviour and keeps
    the camera's own converge-then-freeze exposure. Three things follow, and
    all three are stated rather than assumed:

      * the frame size is NEGOTIATED, never imposed. The session asks for
        READ_PROFILE and a client whose camera cannot reach it sends the
        largest rung it can and says so; the run carries on at THAT size and
        reports it, because a 1280x720 read of one fixture is a real
        measurement. A client that never adopts any size refuses by name.
      * a manual integration time or gain the camera did not TAKE refuses by
        name, on the read-back, before the room goes dark — never measured
        under whatever the camera chose instead while reporting the numbers
        that were asked for.
      * a long integration time WIDENS the capture windows so MIN_FRAMES is
        still averaged (`capture_window`), and one so long that no legal
        window can refuses by name.

    AND SINCE 2026-09-09 THE INTEGRATION TIME IS BOUNDED BY THE SHORT
    REGIME, and COMMANDED rather than left to converge. `short_exposure.cap`
    (that module's docstring is the binding statement) holds it at or under
    the longest time this camera can deliver WITHOUT dropping its own frame
    rate, and pins `exposure_dynamic_framerate` off for the run. Three
    things follow:

      * a caller asking for MORE has its value shortened and SAID
        (`result.notes`), never silently substituted;
      * a caller asking for LESS is never overridden upward;
      * a caller asking for NOTHING gets the ceiling commanded, because a
        run that bounds nothing and pins the frame-rate control off would be
        measured at whatever the camera happened to converge to — which on
        his own kiosk is the half of the range this instrument does not
        trust, and pinning the control off makes a long converged value
        worse rather than better.

    The regime is on the stored result (`exposure_ceiling`), not only in a
    note: a decode is only as good as the regime it was read in.

    Restored in the same `finally` as everything else this run borrows: the
    session goes back to the map's own 320x180 with no manual levers, so a
    night of ordinary footprint runs after a commissioning pass costs what
    it always did — and that same all-default request is what UN-PINS the
    frame-rate switch, which is how his own camera setting comes back.

    RESTORES IN A `finally`, three separate things, in the order they were
    taken: the hold (the lights), any virtual this run brought up, and the
    session's full-frame ring."""
    started = deps.clock()
    started_wall = deps.wall()
    sess = deps.session
    result = RunResult(mapper_id=mapper_id, ok=False,
                       pose_id=getattr(sess, "pose_id", ""),
                       repeats=max(1, min(2, int(repeat or 1))))

    refusal = sess.refusal()
    if refusal:
        result.reason = refusal
        result.refusal = "camera_lock"
        return result
    if not deps.spectra_owns():
        result.reason = (
            "commissioning needs Disco Lights to be driving the lights: the "
            "pattern lamp is an effect inside this process, and the external "
            "LedFX service does not have it. Take the room back on the "
            "ownership bar, then press Commission again.")
        result.refusal = "ownership"
        return result
    # THE RUN WAS ALREADY STOPPED (HOUS-372-12) — the same hole the readings
    # had, in the other declared item kind. House read the reset at line
    # ~1716 below but drove only map items through a night; a commission
    # item behaves identically, so it is fixed identically. Refused before
    # the composition is resolved and long before the gray-code stack is
    # lit, so a stopped night commissions nothing.
    stopped = run_stop.stopped()
    if stopped:
        result.reason, result.refusal = stopped, "stopped"
        return result

    try:
        scope = await room_mapping.live_virtual_ids(deps.get_virtuals)
        virtuals = await deps.get_virtuals() or {}
    except Exception as exc:                           # noqa: BLE001
        named = mapping_refusals.ownership_refusal(exc)
        if named is None:
            raise
        result.reason, result.refusal = named, "ownership"
        return result

    chains = {}
    try:
        chains = await deps.carrier_devices() or {}
    except Exception as exc:                           # noqa: BLE001
        result.problems.append(
            f"the device list could not be read ({exc}), so the substitution "
            f"falls back to whatever virtual addresses each fixture")
    try:
        composition = resolve_composition(mapper_id, virtuals,
                                          chains.get(mapper_id) or [])
    except CompositionRefused as exc:
        result.reason, result.refusal = str(exc), "composition"
        return result
    result.composition = composition.as_dict()
    result.notes.extend(composition.notes)

    # THE STORED LAYOUT IS ALWAYS DERIVED AT THE COMPOSITION'S OWN SIZE and
    # sliced per target afterwards (`slice_layout`) — deriving it at a
    # slice's size would fold the mapper's rows against the wrong pixel
    # count and invent an arrangement out of arithmetic.
    if layout is None:
        layout, layout_note = stored_layout(
            mapper_id, virtuals.get(mapper_id) or {}, composition.total,
            load_profile(mapper_id))
    else:
        layout_note = "supplied by the caller"
    result.layout_note = layout_note

    specs = expand_targets(composition, targets)
    result.target_specs = list(specs)
    whole_only = specs == [TARGET_ALL]
    if not whole_only:
        result.notes.append(
            f"Commissioning {len(specs)} targets one at a time "
            f"({', '.join(specs)}) rather than the stitched composition — "
            f"each is gray-coded and judged on its own, against its own "
            f"slice of the same stored ground truth.")

    entries: list[dict] = []
    sess.keep_full_frames = True
    # NOT A BARE `= None` (HOUS-372-12): a stop belongs to the night, not to
    # the stage in flight when it arrived. This clears the previous stage's
    # `run_abort` and re-seeds a live stop, so the four `RunAborted` checks
    # below — which have always been right — are reached with the stop
    # still in hand.
    run_stop.seed(sess)
    req = camera or capture_settings.CameraRequest()
    # THE FRAME SIZE IS THIS READ'S, not the caller's to lower: a
    # commissioning decode at the map's own 320x180 is the failure of
    # 2026-09-01. A caller may still name a SMALLER rung deliberately (the
    # exposure comparison does not need 1080p), which is why the request's
    # own value wins when it carries one.
    req = capture_settings.CameraRequest(
        frame_size=req.frame_size or READ_PROFILE,
        exposure_time=req.exposure_time, gain=req.gain,
        white_balance=req.white_balance, focus=req.focus,
        dynamic_framerate=req.dynamic_framerate,
        notes=list(req.notes))
    # THE SHORT-EXPOSURE REGIME (2026-09-09). A gray-code stack is ONE
    # measurement against one dark and one full reference, so a camera that
    # renegotiates its own timing part-way through it corrupts the decode
    # rather than one row of it — which is the failure his kiosk Brio
    # produced twice, in two shapes, in one evening. So this run commands
    # an integration time inside the range that camera can actually hold
    # and pins `exposure_dynamic_framerate` off for its own duration.
    # `spectra/services/short_exposure.py` is the binding statement,
    # including for why the ceiling is COMMANDED when the caller named
    # nothing rather than left to whatever the camera converged to.
    req, exposure_ceiling, ceiling_note = short_exposure.cap(
        req, sess.camera_lock_view())
    if ceiling_note:
        result.notes.append(ceiling_note)
    result.exposure_ceiling = exposure_ceiling.as_dict()
    capture_s, too_long = capture_window(
        req.exposure_time, sess.observed_fps() or mapping_session.FRAME_FPS)
    if too_long:
        result.reason, result.refusal = too_long, "exposure"
        sess.keep_full_frames = False
        return result
    plan = _ActivationPlan(composition)
    activation = await room_mapping.activate_for_capture(plan, scope, deps)
    scope = activation.scope
    result.problems.extend(activation.failed)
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
        await sess.apply_camera(req)
        got = await sess.await_frame_size(req.frame_size, FRAME_SWITCH_WAIT_S)
        # See `room_mapping`'s own call: a frame is not an answer about the
        # LEVERS, and the gate below must not read the previous request's.
        await sess.await_camera(FRAME_SWITCH_WAIT_S)
        result.camera = {"requested": req.as_wire(),
                         "frame_size": {"width": got[0], "height": got[1]},
                         "source_size": {"width": sess.source_size[0],
                                         "height": sess.source_size[1]},
                         "lock": sess.camera_lock_view(),
                         "capture_s": round(capture_s, 3),
                         "observed_fps": sess.observed_fps()}
        # BOTH GATES, BEFORE THE ROOM GOES DARK. A frame size the client
        # never adopted, or a manual lever the camera did not take, would
        # each produce a run whose numbers describe something other than
        # what was asked for — which is worse than no run.
        problem = sess.frame_refusal(req.frame_size) or sess.camera_refusal()
        if problem:
            # Raised rather than returned so it leaves through the SAME
            # `finally` every other end of this run does — the camera goes
            # back to the map's frame size, the strips this run brought up
            # go back down, and the result is finished off below.
            raise CameraRefused(problem)
        if got != tuple(req.frame_size):
            # AN HONEST DOWNGRADE IS A NOTE, NOT A REFUSAL: the camera has
            # what it has, the read is real, and the resolution report will
            # refuse on its own terms if this rung cannot carry the target.
            result.notes.append(
                f"This camera reads at {got[0]}x{got[1]}, not the "
                f"{req.frame_size[0]}x{req.frame_size[1]} this test asks "
                f"for — the run went ahead at that size, and a target it "
                f"cannot resolve refuses on its own measurement rather than "
                f"on this.")
        if capture_s > CAPTURE_S:
            result.notes.append(
                f"The requested integration time lowers what this camera can "
                f"deliver, so each capture window was widened from "
                f"{CAPTURE_S:g}s to {capture_s:g}s to still average "
                f"{MIN_FRAMES} frames — this run is about "
                f"{(capture_s - CAPTURE_S) * len(result.target_specs) * (3 + 2 * gray_code.bits_needed(composition.total)):.0f}s "
                f"longer than the shipped protocol.")
        fixtures = await _fixtures_for(composition, chains, deps)
        readings = await fixture_brightness.read_all(fixtures)
        warning = fixture_brightness.warning_for(readings)
        if warning:
            result.problems.append(warning)
        resolved_instrument = (instrument if instrument is not None
                               else _safe_instrument(result))
        async with fixture_brightness.measured_as_is(fixtures, readings) as as_is:
            for spec in specs:
                entries.append(await _run_target(
                    deps, scope, composition, spec, layout, layout_note,
                    result, result.repeats, resolved_instrument, capture_s))
        if as_is.note:
            result.notes.append(as_is.note)
    except StreamLagRefused as exc:
        # NOT ONE PICTURE OF THE STACK WAS TAKEN. The measurement itself is
        # on the result (`result.stream_lag`), so the record says what the
        # refusal was measured from rather than only that it happened.
        result.reason, result.refusal = str(exc), "stream_lag"
    except CameraRefused as exc:
        result.reason, result.refusal = str(exc), "camera"
    except (RunAborted, HoldRefused) as exc:
        result.reason = str(exc)
        result.refusal = ("aborted" if isinstance(exc, RunAborted) else "hold")
    except Exception as exc:                           # noqa: BLE001
        named = mapping_refusals.ownership_refusal(exc)
        if named is None:
            raise
        result.reason, result.refusal = mapping_refusals.MID_RUN_LOSS, "ownership"
    finally:
        sess.keep_full_frames = False
        sess.full.clear()
        # BACK TO THE MAP'S OWN FRAME AND NO MANUAL LEVERS. A commissioning
        # read borrows a 1080p wire and possibly a long integration time;
        # leaving either in place would make every ordinary footprint run
        # after it cost thirty-six times the bandwidth and expose for a
        # regime it never asked for.
        try:
            # ALL LEVERS AND SWITCHES NAMED NULL. For the four levers that
            # is "stop asking"; for the PINNED SWITCH it is also what hands
            # HIS OWN `exposure_dynamic_framerate` back — the client
            # remembered the value it read before the pin and writes it
            # here (`spectra/capture_client/camera.py::_apply_switches`).
            # An all-default request is exactly that message, which is why
            # this line did not have to change shape to own a control.
            await sess.apply_camera(capture_settings.CameraRequest(
                frame_size=capture_settings.MAP_PROFILE))
        except Exception:                              # noqa: BLE001
            logger.warning("commissioning: could not put the camera back to "
                           "the map's own frame size", exc_info=True)
        restore = await room_mapping.deactivate_after_capture(activation, deps)
        if restore.left_on:
            result.problems.append(
                f"left rendering after the capture (they were idle before "
                f"it): {', '.join(restore.left_on)} — turn them off on the "
                f"devices page, or run this again")
        if restore.not_restored:
            result.problems.append(
                mapping_refusals.carrier_not_restored(restore.not_restored))

    result.seconds = deps.clock() - started
    await _judge_contamination(deps, result, started_wall, deps.wall())

    if whole_only:
        # ONE TARGET, AND IT IS THE WHOLE COMPOSITION: the result keeps its
        # original shape exactly — no `targets` list, no aggregate — so
        # every existing caller and every existing proof reads what it
        # always read.
        entry = entries[0] if entries else {}
        result.resolution = entry.get("resolution") or result.resolution
        result.ambient = entry.get("ambient") or result.ambient
        result.decodes = entry.get("decodes") or []
        result.agreement = entry.get("agreement") or {}
        if entry.get("table"):
            result.table = entry["table"]
            result.ok = True
        else:
            if not result.reason:
                result.reason = (entry.get("reason") or
                                 "no capture stack was decoded — see the "
                                 "problems for why")
            if not result.refusal:
                result.refusal = str(entry.get("refusal") or "")
        return result

    # A TARGET THE RUN NEVER REACHED IS STILL A TARGET. An abort, a refused
    # hold or an ownership loss ends the whole run mid-set, so the targets
    # after it were never appended — and an aggregate over only the ones
    # that happened to finish is precisely the silently-shrinking
    # denominator `compare.aggregate` exists to refuse. They are filled in
    # here, in the order they were going to run, so the table reports the
    # set that was ASKED FOR rather than the subset that answered.
    done = {e.get("target") for e in entries}
    entries = [next(e for e in entries if e.get("target") == spec)
               if spec in done else
               {"target": spec, "label": spec, "ok": False,
                # "not_attempted" ALWAYS, whatever ended the run: at the
                # target's own level the fact is that nobody looked, and
                # the run's own sentence says why.
                "reason": ("the run ended before this target was reached"
                           + (f": {result.reason}" if result.reason else "")),
                "refusal": "not_attempted",
                "composition": {}, "resolution": {}, "ambient": {},
                "decodes": [], "agreement": {}, "table": None, "notes": []}
               for spec in specs]
    result.targets = entries
    result.resolution = next((e.get("resolution") for e in entries
                              if e.get("resolution")), result.resolution)
    result.ambient = next((e.get("ambient") for e in entries
                           if e.get("ambient")), result.ambient)
    result.table = compare.aggregate(entries)
    # A RUN-LEVEL REFUSAL IS A REFUSAL even when some targets were judged
    # before it: the judged tables are kept and stored, but the run did not
    # complete, and `ok` is what the route turns into a 200.
    result.ok = any(e.get("table") for e in entries) and not result.refusal
    if not result.ok and not result.reason:
        result.reason = "; ".join(
            f"{e.get('label')}: {e.get('reason')}" for e in entries
            if e.get("reason")) or "no target produced a decode"
        result.refusal = str(entries[0].get("refusal") or "")
    return result


def _safe_instrument(result: RunResult) -> dict[str, float]:
    try:
        return instrument_latencies()
    except Exception as exc:                           # noqa: BLE001
        result.problems.append(
            f"the per-device instrument's own readings could not be read "
            f"({exc}), so the latency row has nothing to compare against")
        return {}


class _ActivationPlan:
    """`room_mapping.activate_for_capture` reads exactly one thing off a
    plan — the virtuals its emitters need — so this is that, and nothing
    else. Reusing that function (rather than a second copy of "bring it up
    and put it back") is what keeps the `active` flag's restore in ONE
    place; the run's own `finally` calls its partner."""

    def __init__(self, composition: Composition) -> None:
        self.emitters = [
            emitters_mod.Emitter(emitter_id=vid, carrier_id=vid, label=vid,
                                 virtual_ids=[vid])
            for vid in composition.virtual_ids]


async def _fixtures_for(composition: Composition, chains: dict,
                        deps: room_mapping.RunDeps) -> list:
    """The live driver objects for the fixtures THIS composition lights —
    never the whole house, so a lamp in another room is neither read nor
    turned up."""
    wanted = set(composition.devices)
    for entries in chains.values():
        for entry in entries or []:
            if entry.get("id") in wanted:
                wanted.add(str(entry["id"]))
    try:
        return [d for d in (await deps.fixture_devices() or [])
                if str(getattr(d, "id", "") or "") in wanted]
    except Exception as exc:                           # noqa: BLE001
        logger.info("commissioning: no driver layer to read brightness: %s", exc)
        return []


# ── the store ──────────────────────────────────────────────────────────────

def _path(path=None):
    return config.COMMISSIONING_FILE if path is None else path


def load_results(path=None) -> list[dict]:
    p = _path(path)
    try:
        if not os.path.exists(p):
            return []
        with open(p, "r", encoding="utf-8") as fh:
            return list(json.load(fh).get("results") or [])
    except Exception:                                  # noqa: BLE001
        logger.exception("commissioning: unreadable result store %s", p)
        return []


def save_result(result: RunResult, path=None) -> dict:
    """Append one run, bounded and atomic — the store convention across
    spectra/. A REFUSED run is stored too: "we tried and the camera was not
    locked" is a fact about the evening, and a store that only keeps
    successes cannot be read as a record of what happened."""
    p = _path(path)
    body = result.as_dict()
    kept = (load_results(p) + [body])[-MAX_STORED_RESULTS:]
    os.makedirs(os.path.dirname(str(p)) or ".", exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(str(p)) or ".",
                               prefix="commissioning", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump({"results": kept}, fh, indent=2, default=_jsonable)
        os.replace(tmp, p)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return body


def _jsonable(value: Any):
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating,)):
        return float(value)
    if isinstance(value, np.ndarray):
        return value.tolist()
    if isinstance(value, float) and math.isnan(value):
        return None
    raise TypeError(f"{type(value).__name__} is not JSON serialisable")
