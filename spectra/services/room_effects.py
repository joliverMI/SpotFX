"""THE ROOM-EFFECTS LAYER — one bounded writer turning a field over the
room's measured light map into a per-emitter brightness gain, applied
MULTIPLICATIVELY at the one write seam.

IT COMPOSES, IT NEVER REPLACES. A room effect is the same shape as the
room's brightness dimmer: a factor the show's own output passes through.
The wave does not fire a scene, does not pick a colour, does not pause the
sequencer — his fish keeps swimming and a Dim Wave over it is one toggle,
not a scene rebuild (the plan's own suggestion card). Two halves, and both
are needed:

  * spectra/services/fx_seam.apply_writes calls `compose()` on every write
    it sends, so the SHOW's own writes already carry the wave's current gain
    and a scene fire mid-wave cannot stomp a fixture back to full;
  * the TICK loop below re-writes `brightness` for each driven virtual at
    TICK_HZ, because a field that travels has to keep moving between the
    show's own (sparse, irregular) writes.

The base each gain multiplies is the show's OWN authored brightness, learned
from the writes passing through compose() and seeded from the live effect
configs at start. Nothing here invents a brightness.

BOUNDED, and by the machinery that was already proven: a run holds the room
through flare_preview_hold.open_program_hold, so the snapshot, the deadline,
the independent sweep, the 3-minute absolute ceiling, the persisted snapshot
a restart lands back, and the 1 ms tween-safe revert are all inherited. The
hold is opened WITHOUT arming preview_pause: the show keeps playing
underneath, which is the plan's own answer to its open question ("ride on
top, like the dimmer" — his call to change, and changing it is one call to
preview_pause.start, not a redesign).

THE CONSEQUENCE OF THAT, STATED RATHER THAN HIDDEN: a running room effect
cannot currently outlive the hold's 3-minute ceiling. For a slice whose
entire safety story is the held-room seam that is the right trade — a
forgotten wave is a 3-minute nuisance, not a lost show — but it does mean
"leave the wave on all evening" is not yet a thing this build does. Lifting
it needs its own lifetime story, not a bigger number.

A GAIN CAN VARY ALONG A STRIP, since his own correction: "A single device
that spans the direction of the wave should be able to show the effect. the
tv mapper is wrapped around a tv. It should be able to run a dimness wave
vertically." An emitter mapped as a PIXEL RANGE (spectra/services/
emitters.py) drives its virtual through a per-pixel gain MASK
(fx/virtual_gain_mask.py) applied at frame assembly, not through the
per-virtual `brightness` write. Two consequences worth knowing before
touching the tick:

  * a masked virtual gets NO brightness write and NO compose() scaling at
    all — the mask multiplies the assembled frame, which already carries
    the show's own brightness, so it composes with the show for free and
    scaling the write as well would square the gain;
  * a masked virtual therefore costs the tick NO seam write. The mask is a
    numpy array handed to a process-global map. That is why the measured
    per-tick cost of a nineteen-emitter TV is lower than of two whole-device
    sconces, not higher (scripts/check_room_effect_mask.py reports both).

A virtual driven ONLY by whole-device emitters keeps the original
single-scalar path, untouched and bit-identical: no mask is installed for
it, and with no mask installed anywhere `fx/virtuals.py`'s multiply is not
reached at all. Asserted, not claimed.

MASKS NEED SPECTRA TO OWN THE LIGHTS. The mask is applied in THIS process's
own frame assembly; when spot-effects owns the room the render happens in
the external LedFX process, where a mask pushed here would do nothing. A
run that would drive a ranged emitter under that ownership is refused by
name rather than running a wave that cannot be seen.

THE WATCHDOG KNOWS. spectra/services/param_watchdog.py restores a param
that has drifted from its baseline with nothing holding it; a running wave
moves `brightness` continuously and by design. The layer therefore
registers as a genuine HOLDER for exactly the (virtual, "brightness") keys
it is driving — the same shape as a pending release or a drift mechanism,
checked per key, never a global stand-down of the watchdog while an effect
runs. A MASKED virtual is deliberately NOT registered: the mask never
touches the effect config the watchdog compares against, so there is
nothing there to be repaired and claiming a holder would be a false one.

WRITE COST IS MEASURED, NOT ASSUMED (the plan's own named risk: "a wave
ticking every emitter at 20 Hz is more write traffic than any current room
mode; the slice measures real cost on two devices before phase 2 scales
it"). Every tick's seam call is timed and `status()` reports p50/p95/max
and the achieved rate, so the number in the report comes from the
instrument rather than from arithmetic.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import tempfile
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

import numpy as np
from pydantic import BaseModel, Field

from fx import virtual_gain_mask
from spectra.engine_port import light_engine
from spectra import config
from spectra.models.room_map import PixelRange, RoomMap
from spectra.services import emitters as emitters_mod
from spectra.services import flare_preview_hold, light_field
from spectra.services.light_field_fields import KINDS, DimWave

logger = logging.getLogger(__name__)

#: Modest, in the plan's own 10-20 Hz band. 15 Hz is one write per virtual
#: per 67 ms — slow enough to be nothing next to a render loop, fast enough
#: that a wave crossing the room in 4 s moves in steps well under what the
#: eye resolves as a step.
TICK_HZ = 15.0
#: How often the driven virtuals' effect TYPES are re-read from the seam.
#: compose() keeps them current for every write that passes through it; this
#: is the belt-and-braces for anything that ever writes another way.
TYPE_REFRESH_S = 10.0
WRITE_TRANSITION_MS = 1        # fx_executor's JUMP_MS convention
COST_SAMPLES = 200
#: The hold window a running effect re-arms. The page heartbeats well inside
#: it; the absolute ceiling still bounds the whole session.
HOLD_HEARTBEAT_S = 15.0


class RoomEffectSpec(BaseModel):
    """One authored effect. Only `dim_wave` is built — the other three kinds
    exist as pure fields (light_field_fields.py) and are deliberately not
    selectable here."""
    id: str = Field(default_factory=lambda: uuid.uuid4().hex[:12])
    room_id: str
    name: str = "Dim Wave"
    kind: str = "dim_wave"
    #: axis units: 1.0 = one full cycle across the whole floor->ceiling axis
    wavelength: float = Field(default=1.0, ge=0.05, le=8.0)
    #: cycles per second the pattern travels; positive = toward the ceiling
    speed: float = Field(default=0.25, ge=-4.0, le=4.0)
    #: how far the trough dips; 0.0 is an exact no-op
    depth: float = Field(default=0.6, ge=0.0, le=1.0)
    #: which of the room's mapped CARRIERS this effect drives; empty = all
    carrier_ids: list[str] = Field(default_factory=list)

    def field(self):
        if self.kind != "dim_wave":
            raise ValueError(
                f"kind {self.kind!r} is declared in the interface but not "
                f"built in this slice — see light_field_fields.KINDS")
        return DimWave(wavelength=self.wavelength, speed=self.speed,
                       depth=self.depth)


# ── the store (authored specs only; running state is never persisted) ──────

def _path(path: Optional[os.PathLike] = None):
    return config.ROOM_EFFECTS_FILE if path is None else path


def load_effects(path: Optional[os.PathLike] = None) -> list[RoomEffectSpec]:
    p = _path(path)
    try:
        if not os.path.exists(p):
            return []
        with open(p, "r", encoding="utf-8") as fh:
            return [RoomEffectSpec(**e) for e in (json.load(fh).get("effects") or [])]
    except Exception:
        logger.exception("room_effects: unreadable store %s", p)
        return []


def save_effects(effects: list[RoomEffectSpec], path: Optional[os.PathLike] = None) -> None:
    p = _path(path)
    os.makedirs(os.path.dirname(str(p)) or ".", exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(str(p)) or ".",
                               prefix="room_effects", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump({"effects": [e.model_dump() for e in effects]}, fh, indent=2)
        os.replace(tmp, p)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def put_effect(spec: RoomEffectSpec, path: Optional[os.PathLike] = None) -> RoomEffectSpec:
    items = [e for e in load_effects(path) if e.id != spec.id] + [spec]
    save_effects(items, path)
    return spec


def delete_effect(effect_id: str, path: Optional[os.PathLike] = None) -> bool:
    items = load_effects(path)
    kept = [e for e in items if e.id != effect_id]
    if len(kept) == len(items):
        return False
    save_effects(kept, path)
    return True


# ── running state ──────────────────────────────────────────────────────────

@dataclass
class _Driven:
    """One emitter as the runner drives it: its measured samples, the
    virtuals its light comes out of, and — for a sub-device emitter — the
    pixel ranges it occupies in them. `ranges` EMPTY is the whole-carrier
    case and the original single-scalar path."""
    emitter_id: str
    samples: Any
    virtual_ids: list[str]
    ranges: list[PixelRange] = field(default_factory=list)
    #: the CARRIER this emitter's light belongs to (the footprint's own
    #: `carrier`) — what a substitute stands in for (D2, see start()).
    carrier: str = ""

    @property
    def whole_carrier(self) -> bool:
        return not self.ranges


@dataclass
class _State:
    running: bool = False
    spec: Optional[RoomEffectSpec] = None
    room_id: str = ""
    driven: list[_Driven] = field(default_factory=list)
    gains: dict[str, float] = field(default_factory=dict)        # virtual -> SCALAR gain
    masks: dict[str, Any] = field(default_factory=dict)          # virtual -> per-pixel gain
    mask_len: dict[str, int] = field(default_factory=dict)       # virtual -> effect pixels
    masked: set = field(default_factory=set)                     # virtuals a mask is installed for
    base: dict[str, float] = field(default_factory=dict)         # virtual -> show brightness
    effect_type: dict[str, str] = field(default_factory=dict)    # virtual -> live type
    #: the run's own clock, None until one starts. `started_at` and every
    #: tick's cost are read on it, so the rates must be too.
    clock: Optional[Callable[[], float]] = None
    started_at: float = 0.0
    ticks: int = 0
    writes: int = 0
    cost_s: deque = field(default_factory=lambda: deque(maxlen=COST_SAMPLES))
    last_error: str = ""
    task: Optional[asyncio.Task] = None
    #: virtuals start() brought up because they were idle — stop() puts back
    #: exactly these and nothing else.
    activated: list = field(default_factory=list)
    #: carriers bringing those up took OFF THE AIR — MEASURED, never
    #: inferred (the capture path's CaptureActivation.displaced, D2). stop()
    #: puts each back on with the flag alone.
    displaced: list = field(default_factory=list)
    #: displaced carrier -> the substitutes now rendering the show for it.
    #: While non-empty, show writes addressed to the carrier land on the
    #: substitutes instead (`redirect_targets`) — writing the carrier would
    #: take #29's repair, reactivate it and evict the substitute.
    redirect: dict = field(default_factory=dict)
    #: carrier -> (effect_type, merged config) of the show writes redirected
    #: away from it, re-landed on the carrier once it is back on (stop()).
    carry: dict = field(default_factory=dict)
    #: idle substitutes not brought up because their fixture is known dark.
    skipped_unreachable: list = field(default_factory=list)


_state = _State()


def _release_masks() -> None:
    """Take every mask this layer installed back out of the render path.

    Guarded on having installed one at all, so a room that never ran a
    sub-device effect never touches fx's map — which is what keeps
    `fx/virtuals.py`'s multiply unreached and the render byte-identical."""
    if _state.masked:
        virtual_gain_mask.apply_masks({})
        _state.masked = set()
    _state.masks = {}


def reset() -> None:
    """Drop every trace of a run — module-global state, so the tests' own
    fixture calls this (the fire_history/param_watchdog precedent: no DI
    seam on the module itself, only on what a run touches)."""
    global _state
    if _state.task is not None:
        _state.task.cancel()
    _release_masks()
    _state = _State()


# ── the composition seam ───────────────────────────────────────────────────

def _live() -> bool:
    """Gains apply only while a run is genuinely live AND the held room is
    still held. The second half matters: flare_preview_hold's revert writes
    the pre-effect config back through the same seam, and scaling THAT by a
    gain would hand the room back dimmed. `active()` is a pure deadline read
    that has already gone False by the time the sweep reverts, and stop()
    clears `running` before an explicit close — so both revert paths land
    unscaled, by construction rather than by ordering luck."""
    if not _state.running:
        return False
    return flare_preview_hold.active()


def gain_for(virtual_id: str) -> float:
    """The SCALAR gain currently applied to this virtual — 1.0 when no
    effect is running, this virtual is not driven, or it is driven by a
    per-pixel MASK instead (a masked virtual has no single gain, which is
    the whole point of the mask)."""
    return _state.gains.get(virtual_id, 1.0) if _live() else 1.0


def compose(virtual_id: str, effect_type: str, cfg: dict) -> dict:
    """Apply the running gain to one write's config, and learn from it.

    Called by fx_seam.apply_writes for every write it sends. Identity — the
    SAME dict object back — whenever nothing is running, so the seam's
    normal path is untouched by this feature's existence.

    Two things are learned here rather than polled: the show's own authored
    `brightness` (the base every gain multiplies) and the virtual's live
    effect type (what the tick loop must name so a brightness write merges
    into the running effect instead of switching it).

    A MASKED virtual's write is returned UNTOUCHED (its `brightness` is
    still learned): its gain is applied per pixel at frame assembly, on top
    of whatever this write lands, so scaling here as well would square it."""
    if not _live():
        return cfg
    if effect_type:
        _state.effect_type[virtual_id] = effect_type
    gain = _state.gains.get(virtual_id)
    if gain is None:
        value = cfg.get("brightness")
        if virtual_id in _state.masks and isinstance(value, (int, float)) \
                and not isinstance(value, bool):
            _state.base[virtual_id] = float(value)
        return cfg
    value = cfg.get("brightness")
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return cfg
    _state.base[virtual_id] = float(value)
    return {**cfg, "brightness": max(0.0, min(1.0, float(value) * gain))}


def holds() -> set[tuple[str, str]]:
    """The (virtual, param) keys a running effect legitimately owns — read
    by param_watchdog.sweep_once so a travelling wave is never "repaired"
    back to its baseline. Empty when nothing is running, so the watchdog's
    behaviour is unchanged by this feature's existence.

    Only SCALAR-driven virtuals appear: a masked virtual's gain never enters
    the effect config the watchdog compares against, so there is nothing
    there to repair and a holder for it would be a claim about a param this
    layer is not actually moving."""
    if not _live():
        return set()
    return {(vid, "brightness") for vid in _state.gains}


# ── the runner ─────────────────────────────────────────────────────────────

def _default_spectra_owns() -> bool:
    """Resolved LAZILY, inside the call: `RunnerDeps` is constructed at
    import time by production_deps()'s callers, and an eager module-level
    import of a singleton-adjacent service is exactly the cold-start crash
    this codebase has already shipped once (see AGENTS.md's Light-mode
    entry)."""
    from spectra.services.room_mapping import spectra_owns_lights
    return spectra_owns_lights()


@dataclass
class RunnerDeps:
    """The seams a run touches. Production wires fx_seam and the real hold;
    the headless proof hands in the same functions pointed at fx.headless,
    and the unit tests hand in fakes."""
    apply_writes: Callable[..., Any]
    get_virtuals: Callable[[], Any]
    open_hold: Optional[Callable[..., Any]] = None
    close_hold: Optional[Callable[[], Any]] = None
    touch_hold: Optional[Callable[[float], Any]] = None
    clock: Callable[[], float] = time.monotonic
    sleep: Callable[[float], Any] = asyncio.sleep
    #: Whether the render loop the mask is applied in is the one driving the
    #: lights. Only a masked (sub-device) run needs it.
    spectra_owns: Callable[[], bool] = _default_spectra_owns
    #: Bring a driven virtual up / put it back. Needed for the same reason
    #: the capture needs it: a copy-mapped carrier's ranges live on the
    #: FIXTURE'S OWN strip, which is typically idle — and the mask
    #: multiplies before a copy expands it, so that strip is the only
    #: surface a wave can actually travel along
    #: (scripts/check_copy_carrier_wave.py measured which side).
    activate: Optional[Callable[[str], Any]] = None
    deactivate: Optional[Callable[[str], Any]] = None
    #: Put a DISPLACED carrier back on the air — the flag alone (D2).
    reactivate: Optional[Callable[[str], Any]] = None
    #: Device ids known dark right now (the take's activation report).
    unreachable_devices: Optional[Callable[[], set]] = None


def production_deps() -> RunnerDeps:
    from spectra.services import fx_seam
    from spectra.services import room_mapping

    async def activate(virtual_id: str) -> None:
        # The same transient activation the capture makes, through the same
        # helper — `room_mapping.transient_activate` is the binding
        # statement for the write ordering that keeps a copy-target
        # device-virtual stored non-activating if a Dim Wave is interrupted
        # mid-run (fx/VENDOR.md #37). `stop()`'s deactivate is the unchanged
        # end-state.
        await room_mapping.transient_activate(virtual_id)

    async def deactivate(virtual_id: str) -> None:
        await fx_seam.set_virtual_active(virtual_id, False)

    async def reactivate(virtual_id: str) -> None:
        await fx_seam.set_virtual_active(virtual_id, True)

    def unreachable_devices() -> set:
        from spectra.services import activation_report
        report = activation_report.current()
        if report is None:
            return set()
        return {str(d.device_id) for d in report.still_dark}

    return RunnerDeps(apply_writes=fx_seam.apply_writes,
                      get_virtuals=fx_seam.get_virtuals,
                      open_hold=flare_preview_hold.open_program_hold,
                      close_hold=flare_preview_hold.close_hold,
                      touch_hold=flare_preview_hold.touch,
                      activate=activate, deactivate=deactivate,
                      reactivate=reactivate,
                      unreachable_devices=unreachable_devices)


class RoomEffectProgram(flare_preview_hold.PreviewProgram):
    """The hold's program: it exists to make the driven virtuals part of the
    hold's SNAPSHOT, and it writes nothing of its own.

    Deliberately no apply_scene call: a room effect rides on top of whatever
    the show is doing, so landing a synthetic scene would be the one thing
    this layer promises never to do. Everything it needs from the hold —
    snapshot, deadline, sweep, ceiling, restart recovery, revert — comes
    from being a program at all."""

    steps = ("arm",)

    def __init__(self, virtual_ids: list[str]) -> None:
        from spectra.services.room_mapping import dark_scene
        # The scene's WRITES are only ever read for their virtual ids (the
        # snapshot basis); they are never applied, which is why a plain
        # per-virtual scene is the right shape and its colours are irrelevant.
        self.hold_scene = dark_scene(list(dict.fromkeys(virtual_ids)))

    async def execute(self, step: str, ctx) -> dict:
        return {"result": "armed", "virtuals": len(self.hold_scene.devices)}


def resolve_driven(room: RoomMap, spec: RoomEffectSpec) -> list[_Driven]:
    """The emitters this effect drives: those the room has actually MAPPED,
    narrowed by the spec's CARRIER selection. An unmapped carrier is
    silently absent from the result — the API reports it by name so "why is
    that sconce not moving" is answered by the page, not by a mystery.

    The selection is by carrier because that is what the page offers and
    what he addresses; a carrier mapped per segment contributes several
    emitters and every one of them is driven or none is.

    TWO LAYERS, AND WHICH ONE WINS. The room's own deselect is
    PARTICIPATION — it decides what the room OFFERS — and it wins outright:
    a carrier sitting out is not driven even by an effect that names it, so
    "sitting out" means one thing everywhere rather than something a
    forgotten effect can quietly override. The spec's own `carrier_ids` are
    the per-effect chips and choose AMONG what the room offers."""
    offered = set(room.selected_carrier_ids())
    wanted = set(spec.carrier_ids) if spec.carrier_ids else None
    out: list[_Driven] = []
    for fp in room.footprints:
        if not fp.mapped:
            continue
        if fp.carrier not in offered:
            continue
        if wanted is not None and fp.carrier not in wanted:
            continue
        out.append(_Driven(emitter_id=fp.emitter_id,
                           samples=light_field.samples_for(fp, room.axis),
                           virtual_ids=list(fp.virtual_ids),
                           ranges=list(fp.ranges),
                           carrier=fp.carrier))
    return out


def compute_gains(driven: list[_Driven], field_fn, t: float,
                  mask_len: Optional[dict[str, int]] = None
                  ) -> tuple[dict[str, float], dict[str, Any]]:
    """emitter gains -> (per-virtual SCALAR gains, per-virtual MASKS).

    An emitter's gain applies to every virtual its light came out of,
    because that is what was measured: the footprint was captured with all
    of them lit together. A RANGED emitter's gain applies only to the pixels
    it was captured over, which is the same rule one step finer.

    THE ONE COMPOSITION RULE, so a virtual reached both ways cannot be
    ambiguous: a mask starts at 1.0 everywhere (pixels no emitter measured
    are left exactly as the show wrote them); each covered pixel takes the
    MEAN of the gains of the emitters covering it (ranges from one device's
    own enumeration never overlap, so the mean only ever arbitrates between
    devices); and any whole-virtual emitter on the same virtual multiplies
    the finished mask uniformly. With no ranges at all the mask dict is
    empty and this is exactly the previous function."""
    lengths = mask_len or {}
    per_emitter = light_field.per_emitter_scalar(
        field_fn, t, samples=[d.samples for d in driven])
    acc: dict[str, Any] = {}
    cnt: dict[str, Any] = {}
    whole: dict[str, float] = {}
    for d in driven:
        g = per_emitter.get(d.emitter_id)
        if g is None:
            continue
        g = max(0.0, min(1.0, float(g)))
        if d.whole_carrier:
            for vid in d.virtual_ids:
                whole[vid] = whole.get(vid, 1.0) * g
            continue
        for rng in d.ranges:
            n = int(lengths.get(rng.virtual_id, 0))
            if n <= 0:
                continue
            lo = max(0, int(rng.start))
            hi = min(n - 1, int(rng.end))
            if lo > hi:
                continue
            a = acc.get(rng.virtual_id)
            if a is None:
                a = acc[rng.virtual_id] = np.zeros(n, dtype=np.float64)
                cnt[rng.virtual_id] = np.zeros(n, dtype=np.float64)
            a[lo:hi + 1] += g
            cnt[rng.virtual_id][lo:hi + 1] += 1.0

    masks: dict[str, Any] = {}
    for vid, a in acc.items():
        c = cnt[vid]
        mask = np.ones_like(a)
        covered = c > 0.0
        mask[covered] = a[covered] / c[covered]
        uniform = whole.pop(vid, 1.0)
        if uniform != 1.0:
            mask *= uniform
        masks[vid] = mask
    return whole, masks


async def start(room: RoomMap, spec: RoomEffectSpec,
                deps: Optional[RunnerDeps] = None) -> dict:
    """Hold the room and start the wave. Returns a stated outcome — never a
    silent no-op — including which of the spec's carriers are not
    mapped."""
    deps = deps or production_deps()
    await stop(deps)
    driven = resolve_driven(room, spec)
    mapped_carriers = set(room.mapped_carriers())
    offered = room.selected_carrier_ids()
    unmapped = [c for c in (spec.carrier_ids or offered)
                if c in offered and c not in mapped_carriers]
    if not driven:
        reason = ("none of the selected carriers has a measured footprint "
                  "yet — map the room first")
        if room.carrier_ids and not offered:
            reason = ("every carrier in this room is deselected, so the "
                      "room offers this effect nothing to drive")
        return {"running": False, "reason": reason, "unmapped": unmapped}
    virtual_ids = sorted({v for d in driven for v in d.virtual_ids})
    ranged = [d for d in driven if not d.whole_carrier]
    if ranged and not deps.spectra_owns():
        return {"running": False,
                "reason": ("this room is mapped below whole-device "
                           "granularity, and a per-pixel gain is applied "
                           "inside Disco Lights' own render loop — which is not "
                           "the one driving the lights right now. Take the "
                           "room back first."),
                "unmapped": unmapped}

    live = await deps.get_virtuals() or {}
    # A driven virtual that is not rendering is brought up the same way the
    # CAPTURE brings it up, and for the same reason: a copy-mapped carrier's
    # measured ranges live on the fixture's own strip, and that strip is the
    # only surface a wave can travel along at all. Recorded so stop() puts
    # back exactly what start() raised.
    idle = [v for v in virtual_ids if not (live.get(v) or {}).get("active", True)
            or not ((live.get(v) or {}).get("effect") or {}).get("type")]
    _state.activated = []
    _state.displaced = []
    _state.redirect = {}
    _state.carry = {}
    # A fixture known dark (the take's own activation report) is not
    # brought up: it cannot render, and trying stalls the start (D2).
    dark = deps.unreachable_devices() if deps.unreachable_devices else set()
    _state.skipped_unreachable = sorted(
        v for v in idle if _devices_of(live.get(v)) & dark)
    idle = [v for v in idle if v not in _state.skipped_unreachable]
    if idle and deps.activate is not None:
        before = _rendering(live)
        for vid in idle:
            try:
                await deps.activate(vid)
                _state.activated.append(vid)
            except Exception:                          # noqa: BLE001
                logger.exception("room effects: could not bring up %s", vid)
        if _state.activated:
            after_live = await deps.get_virtuals() or {}
            await _stand_in_for_displaced(deps, live, after_live, before)
            live = await deps.get_virtuals() or {}
    base: dict[str, float] = {}
    types: dict[str, str] = {}
    mask_len: dict[str, int] = {}
    for vid in virtual_ids:
        entry = live.get(vid) or {}
        eff = (entry.get("effect") or {})
        if eff.get("type"):
            types[vid] = eff["type"]
            b = (eff.get("config") or {}).get("brightness")
            base[vid] = float(b) if isinstance(b, (int, float)) and not isinstance(b, bool) else 1.0
            mask_len[vid] = emitters_mod.effective_pixel_count(entry)
    known = [v for v in virtual_ids if v in types]
    if not known:
        await _hand_back(deps)
        return {"running": False,
                "reason": ("none of the mapped virtuals is rendering an "
                           "effect right now — is Disco Lights driving the room?"),
                "unmapped": unmapped}
    unsized = sorted({r.virtual_id for d in ranged for r in d.ranges
                      if r.virtual_id in types and mask_len.get(r.virtual_id, 0) <= 0})
    if unsized:
        return {"running": False,
                "reason": (f"cannot tell how many pixels these virtuals have, "
                           f"so a per-pixel gain has nowhere to land: "
                           f"{', '.join(unsized)}"),
                "unmapped": unmapped}

    if deps.open_hold is not None:
        held = await deps.open_hold(RoomEffectProgram(known), 1.0, step="arm",
                                    heartbeat_timeout_s=HOLD_HEARTBEAT_S)
        if not (held or {}).get("held"):
            await _hand_back(deps)
            return {"running": False,
                    "reason": f"the room could not be held: "
                              f"{(held or {}).get('reason') or 'no writes'}",
                    "unmapped": unmapped}

    _state.running = True
    _state.spec = spec
    _state.room_id = room.id
    _state.driven = [_Driven(d.emitter_id, d.samples,
                             [v for v in d.virtual_ids if v in types],
                             [r for r in d.ranges if r.virtual_id in types],
                             d.carrier)
                     for d in driven]
    _state.base = base
    _state.effect_type = types
    _state.mask_len = mask_len
    _state.masks = {}
    _state.masked = set()
    masked_virtuals = sorted({r.virtual_id for d in _state.driven
                              for r in d.ranges})
    # Only SCALAR-driven virtuals get a starting gain: a masked one is
    # driven per pixel and never carries a single number.
    _state.gains = {v: 1.0 for v in known if v not in set(masked_virtuals)}
    _state.clock = deps.clock
    _state.started_at = deps.clock()
    _state.ticks = 0
    _state.writes = 0
    _state.cost_s.clear()
    _state.last_error = ""
    _state.task = asyncio.create_task(_run(deps), name="spectra-room-effect")
    return {"running": True, "effect": spec.model_dump(),
            "emitters": [d.emitter_id for d in _state.driven],
            "virtuals": known, "unmapped": unmapped,
            "masked_virtuals": masked_virtuals,
            "mask_pixels": {v: mask_len.get(v, 0) for v in masked_virtuals},
            "scalar_virtuals": sorted(_state.gains),
            "displaced": list(_state.displaced),
            "standing_in": {c: list(s) for c, s in _state.redirect.items()},
            "skipped_unreachable": list(_state.skipped_unreachable),
            "tick_hz": TICK_HZ}


async def stop(deps: Optional[RunnerDeps] = None) -> dict:
    """Stop the wave and hand the room back.

    ORDER IS LOAD-BEARING: `running` goes False FIRST and every MASK comes
    out of the render path BEFORE the hold is closed, so the hold's revert
    write passes through compose() unscaled AND is rendered unmasked. The
    room comes back at the brightness it had, not at the brightness the wave
    happened to be on — and a mask left installed for even one frame after
    the revert would hand the room back dimmed in a way no write could
    correct."""
    deps = deps or production_deps()
    was = _state.running
    _state.running = False
    activated, _state.activated = list(_state.activated), []
    # Twice, deliberately. Here so the render thread stops seeing the mask
    # immediately rather than for however long cancelling the runner takes;
    # and again below because a tick already INSIDE _write_tick when the
    # cancel arrives can reinstall one, and that is the copy the revert
    # depends on. _release_masks() is idempotent.
    _release_masks()
    task, _state.task = _state.task, None
    if task is not None and not task.done():
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        except Exception:                              # noqa: BLE001
            logger.exception("room_effects: runner raised on cancel")
    _state.gains = {}
    _release_masks()          # see above: the runner is fully stopped now
    if deps.close_hold is not None:
        await deps.close_hold()
    # AFTER the hold's revert, never before: the revert write goes to the
    # virtual, so putting it back to sleep first would leave the strip
    # holding the wave's last frame instead of the show's own state.
    _state.activated = activated
    handed = await _hand_back(deps)
    return {"stopped": bool(was), "deactivated": activated, **handed}


async def _hand_back(deps: RunnerDeps) -> dict:
    """Put the substitutes back to sleep, THEN the displaced carriers back
    on the air with the FLAG ALONE (deps.reactivate — never a lamp write,
    which would destroy the effect the carrier still holds), THEN land the
    show writes redirected away from each carrier while it was off. The
    substitute must sleep first, or the device-layer exclusion fires the
    other way and knocks the carrier straight back off. Idempotent."""
    activated, _state.activated = list(_state.activated), []
    displaced, _state.displaced = list(_state.displaced), []
    carry, _state.carry = dict(_state.carry), {}
    _state.redirect = {}
    for vid in activated:
        if deps.deactivate is None:
            break
        try:
            await deps.deactivate(vid)
        except Exception:                              # noqa: BLE001
            logger.warning("room effects: could not put %s back to sleep",
                           vid, exc_info=True)
    restored: list[str] = []
    not_restored: list[str] = []
    for vid in displaced:
        if deps.reactivate is None:
            not_restored.append(vid)
            continue
        try:
            await deps.reactivate(vid)
            restored.append(vid)
        except Exception:                              # noqa: BLE001
            logger.exception("room effects: could not put %s back on the air",
                             vid)
            not_restored.append(vid)
    writes = [{"virtual_id": c, "effect_type": t, "config": cfg,
               "room_effect": True}
              for c, (t, cfg) in carry.items() if c in restored]
    if writes:
        try:
            await deps.apply_writes(writes)
        except Exception:                              # noqa: BLE001
            logger.exception("room effects: the show writes made while %s "
                             "was standing in did not re-land", restored)
    if not_restored:
        logger.critical("room effects: %s left OFF THE AIR — re-fire a scene "
                        "to bring it back", not_restored)
    return {"restored": restored, "not_restored": not_restored}


def _devices_of(entry: Optional[dict]) -> set[str]:
    return {str(seg[0]) for seg in ((entry or {}).get("segments") or [])}


def _rendering(live: dict) -> set[str]:
    return {vid for vid, e in live.items()
            if (e or {}).get("active")
            and ((e or {}).get("effect") or {}).get("type")}


async def _stand_in_for_displaced(deps: RunnerDeps, before_live: dict,
                                  after_live: dict, before: set[str]) -> None:
    """D2 (Light Show room proof, 2026-10-04): bringing a substitute up
    takes the copy-mapped carrier standing in front of it OFF THE AIR
    (fx/devices Device.add_segments_batch), so the wave used to multiply a
    BLACK lamp and leave the carrier dark after stop. Measure what stopped
    rendering, then make each substitute render the CARRIER'S OWN EFFECT —
    the show — so the wave modulates the show, and record the redirect
    that keeps the show's later writes on the substitutes."""
    now = _rendering(after_live)
    displaced = sorted(before - now - set(_state.activated))
    _state.displaced = displaced
    for carrier in displaced:
        eff = ((before_live.get(carrier) or {}).get("effect") or {})
        if not eff.get("type"):
            continue
        cdev = _devices_of(before_live.get(carrier))
        subs = [v for v in _state.activated
                if _devices_of(after_live.get(v)) & cdev]
        if not subs:
            continue
        _state.redirect[carrier] = subs
        writes = [{"virtual_id": v, "effect_type": eff["type"],
                   "config": dict(eff.get("config") or {}),
                   "room_effect": True} for v in subs]
        try:
            await deps.apply_writes(writes)
        except Exception:                              # noqa: BLE001
            logger.exception("room effects: could not put the show on %s", subs)
    if displaced:
        logger.info("room effects: bringing up %s took %s off the air; the "
                    "substitutes now render the show for it",
                    _state.activated, displaced)


def redirect_targets(virtual_id: str) -> Optional[list[str]]:
    """The substitutes standing in for `virtual_id`, or None. Called by the
    write seams (fx_seam, fx_executor) for every write."""
    if not _state.redirect:
        return None
    return _state.redirect.get(virtual_id)


def note_redirected(virtual_id: str, effect_type: str, cfg: dict) -> None:
    """Remember a show write redirected away from a carrier, merged, so
    stop() re-lands the newest show state on it."""
    prev_type, prev = _state.carry.get(virtual_id, (effect_type, {}))
    merged = dict(prev) if prev_type == effect_type else {}
    merged.update(cfg or {})
    _state.carry[virtual_id] = (effect_type, merged)


async def _run(deps: RunnerDeps) -> None:
    """The tick loop. Paced against the DEADLINE, not by sleeping a whole
    period after the work: an in-process seam write costs real milliseconds
    (see write_cost()), and sleeping a full period on top of it drifts the
    achieved rate below the target — which would make a wave's speed knob
    mean something slightly different from what it says."""
    period = 1.0 / TICK_HZ
    t0 = deps.clock()
    due = t0
    last_types = t0
    spec = _state.spec
    field_fn = spec.field()
    while _state.running:
        try:
            if deps.open_hold is not None and not flare_preview_hold.active():
                # The hold lapsed (an abandoned page, the ceiling) and its
                # sweep has already handed the room back — a wave must not
                # keep writing over a room it no longer holds.
                _state.running = False
                _state.last_error = "the held room lapsed — the wave stopped with it"
                # The sweep has already written the pre-effect config back;
                # a mask still installed would keep dimming that.
                _release_masks()
                break
            now = deps.clock()
            if deps.touch_hold is not None:
                await deps.touch_hold(HOLD_HEARTBEAT_S)
            if now - last_types >= TYPE_REFRESH_S:
                last_types = now
                await _refresh_types(deps)
            _state.gains, _state.masks = compute_gains(
                _state.driven, field_fn, now - t0, _state.mask_len)
            await _write_tick(deps)
            _state.ticks += 1
        except asyncio.CancelledError:
            raise
        except Exception as exc:                       # noqa: BLE001
            _state.last_error = str(exc)
            logger.exception("room_effects: tick failed")
        due += period
        # Never sleep zero in a hot loop and never try to CATCH UP by
        # firing several ticks back to back: a wave that fell behind should
        # simply be where it is now (its phase is a function of wall time),
        # so a missed tick is skipped, not replayed.
        remaining = due - deps.clock()
        if remaining <= 0:
            due = deps.clock() + period
            remaining = period
        await deps.sleep(remaining)


async def _refresh_types(deps: RunnerDeps) -> None:
    live = await deps.get_virtuals() or {}
    for vid in list(_state.effect_type):
        entry = live.get(vid) or {}
        eff = (entry.get("effect") or {})
        if eff.get("type"):
            _state.effect_type[vid] = eff["type"]
        # A virtual's pixel count can change under a config edit, and a mask
        # of the wrong length is SKIPPED at the render (never resampled) —
        # so the length is re-read on the same GET rather than trusted from
        # the moment the run started.
        n = emitters_mod.effective_pixel_count(entry)
        if n > 0 and vid in _state.mask_len:
            _state.mask_len[vid] = n


async def _write_tick(deps: RunnerDeps) -> None:
    """One tick's writes: a partial config carrying only `brightness`, on
    the virtual's CURRENT effect type, so the vendored engine merges it into
    the running effect rather than rebuilding one.

    `room_effect` marks the payload so compose() leaves it alone — this
    write already carries the gain, and scaling it a second time would
    square the wave.

    A MASKED virtual is not written at all: its gain is a float array handed
    to fx's per-virtual mask map and multiplied into the assembled frame,
    which already carries the show's own brightness. Installing masks costs
    no seam call, so the measured per-tick cost falls as granularity gets
    finer rather than rising — the opposite of the plan's named risk, and
    reported by the instrument either way (write_cost())."""
    started = deps.clock()
    if _state.masks or _state.masked:
        virtual_gain_mask.apply_masks(_state.masks)
        _state.masked = set(_state.masks)
    writes = []
    for vid, gain in _state.gains.items():
        etype = _state.effect_type.get(vid)
        if not etype:
            continue
        base = _state.base.get(vid, 1.0)
        writes.append({"virtual_id": vid, "effect_type": etype,
                       "config": {"brightness": max(0.0, min(1.0, base * gain))},
                       "room_effect": True})
    if writes:
        await deps.apply_writes(writes, transition_ms=WRITE_TRANSITION_MS)
        _state.writes += len(writes)
    _state.cost_s.append(deps.clock() - started)


# ── status / cost ──────────────────────────────────────────────────────────

def _pct(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    i = min(len(s) - 1, max(0, int(round(q * (len(s) - 1)))))
    return s[i]


def write_cost() -> dict:
    """The measured cost of driving this wave — the plan's named risk,
    answered with the instrument rather than with arithmetic. `per_tick_ms`
    is the time ONE seam call carrying every driven virtual takes, which is
    what actually competes with the render loop. It and both rates are on the
    run's own clock (`RunnerDeps.clock`): wall time in production."""
    costs = [c * 1000.0 for c in _state.cost_s]
    elapsed = max(1e-9, _state.clock() - _state.started_at) if _state.clock else 0.0
    return {
        "samples": len(costs),
        "virtuals_per_tick": len(_state.gains) + len(_state.masks),
        "written_per_tick": len(_state.gains),
        "masked_per_tick": len(_state.masks),
        "mask_pixels_per_tick": int(sum(_state.mask_len.get(v, 0)
                                        for v in _state.masks)),
        "per_tick_ms": {"p50": round(_pct(costs, 0.5), 3),
                        "p95": round(_pct(costs, 0.95), 3),
                        "max": round(max(costs), 3) if costs else 0.0},
        "ticks": _state.ticks,
        "writes": _state.writes,
        "target_tick_hz": TICK_HZ,
        "achieved_tick_hz": round(_state.ticks / elapsed, 2) if elapsed else 0.0,
        "writes_per_s": round(_state.writes / elapsed, 1) if elapsed else 0.0,
    }


def status() -> dict:
    return {
        "running": _state.running,
        "live": _live(),
        "room_id": _state.room_id,
        "effect": _state.spec.model_dump() if _state.spec else None,
        "emitters": [d.emitter_id for d in _state.driven],
        "gains": {k: round(v, 4) for k, v in _state.gains.items()},
        "masks": {k: {"pixels": int(np.asarray(m).size),
                      "min": round(float(np.min(m)), 4),
                      "max": round(float(np.max(m)), 4)}
                  for k, m in _state.masks.items()},
        "mask_engine": light_engine().gain_mask_stats(),
        "base": {k: round(v, 4) for k, v in _state.base.items()},
        "held_params": sorted(f"{v}:{p}" for v, p in holds()),
        "cost": write_cost(),
        "last_error": _state.last_error,
        "kinds": KINDS,
    }
