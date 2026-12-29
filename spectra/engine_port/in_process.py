"""InProcessEngine: EnginePort over today's calls, in this process.

Each method makes exactly the call Spectra makes today for the same job —
fx_seam.apply_writes for an effect switch, the facade executor's glide and
jump, fx.device_output for per-light output, fx.pulse_modulation,
the handover and release services, the Devices page's own functions, the
live stack's freshness and feeds — and turns its answer into a reply
message. What it adds:

  * a refusal comes back as a Refusal in the reply instead of an
    exception, so a remote caller can read it the same way;
  * a write carrying Timing is checked against what NowPlaying last said
    (its song, its scene, its mark neither landed nor on its way), waits on the steady
    clock (time.monotonic) until it is due, is checked again, then makes
    the same call; the reply comes at once with the due moment;
  * values leaving the engine are copied into plain Python values, so no
    fx object, numpy array or live buffer reaches the caller.

Every write has two faces over one call. The reply methods answer with a
message. `apply` and `apply_now` are for the callers in this process: they
raise what today's call raises, return what it returns, and add no await, so
a moved caller behaves as it did. docs/agents/engine-port.md maps every
message to the call it wraps.

This is the one module in spectra/engine_port allowed to import fx
(spectra/engine_port/fx_imports_allowed.txt).
"""
from __future__ import annotations

import asyncio
import base64
import contextlib
import copy
import dataclasses
import logging
import os
import time
from collections import OrderedDict, deque
from typing import Any, AsyncIterator, Awaitable, Callable, Optional

from spectra.engine_port import messages as m

logger = logging.getLogger(__name__)

#: How often an open feed re-checks that the live stack it watches is
#: still the one running, so a feed ends when the stack goes down.
FEED_RECHECK_S = 0.5

#: Landed planned-write marks remembered so each fires once; the oldest are
#: forgotten past this many, far more than one song plans.
MARKS_KEPT = 4096

#: Planned writes refused at their moment, kept for EngineStatus.
RECENT_REFUSALS_KEPT = 50

_UNTOLD = object()

#: What this engine answers a base show request: it gives the lights to
#: whoever the ownership record names, not to one show at a time.
NO_BASE_SHOWS = ("this engine has no base shows; the ownership record says "
                 "who holds its lights")

#: What this engine answers a hold request. A preview on this engine writes
#: its effects over the show and puts them back itself.
NO_HOLD = "this engine has no hold; a preview here writes over the show"


class _Refused(Exception):
    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.refusal = m.Refusal(code, detail)


def _refusal(exc: BaseException) -> m.Refusal:
    if isinstance(exc, _Refused):
        return exc.refusal
    from fx import light_ownership
    from spectra.services import fx_seam, handover
    from spectra.services.device_console import DeviceOpError
    # HostNotReady subclasses HandoverInProgress, so it is tested first.
    if isinstance(exc, fx_seam.HostNotReady):
        code = "not-ready"
    elif isinstance(exc, fx_seam.RoomReleased):
        code = "released"
    elif isinstance(exc, fx_seam.HandoverInProgress):
        code = "handing-over"
    elif isinstance(exc, (light_ownership.OwnershipError, m.OwnershipRefused)):
        code = "ownership"
    elif isinstance(exc, handover.HandoverRefused):
        code = "not-prepared"
    elif isinstance(exc, (DeviceOpError, ValueError)):
        code = "invalid"
    else:
        code = "failed"
        logger.warning("engine port: %s did not land", type(exc).__name__,
                       exc_info=exc)
    return m.Refusal(code, str(exc) or type(exc).__name__)


def _refuse_planned(msg: m.Message) -> None:
    if getattr(msg, "timing", None) is not None:
        raise ValueError("a planned write goes through its reply method")


def _ownership(record) -> m.Ownership:
    h = record.handover
    return m.Ownership(
        owner=record.owner, updated_wall_s=float(record.updated_at),
        handover=None if h is None else m.HandoverState(
            from_owner=h.from_world, to_owner=h.to_world, step=h.step,
            started_wall_s=float(h.started_at)))


def _current_ownership() -> m.Ownership:
    from fx import light_ownership
    return _ownership(light_ownership.load())


# ── the calls, shared by both faces ─────────────────────────────────────────

def _fading(seconds: Optional[float]):
    """fx.background_fade's override around one write; None changes nothing."""
    if seconds is None:
        return contextlib.nullcontext()
    from fx import background_fade
    return background_fade.fading(seconds)


async def _set_effects(msg: m.SetEffects) -> None:
    from spectra.services import fx_seam
    writes = [{"virtual_id": w.group, "effect_type": w.effect_type,
               "config": copy.deepcopy(w.config)} for w in msg.writes]
    # Only the arguments that say something, so the seam's own defaults stand.
    kwargs: dict = {"transition_ms": msg.transition_ms}
    if msg.cut:
        kwargs["cut"] = True
    if msg.program is not None:
        kwargs["program"] = copy.deepcopy(msg.program)
    with _fading(msg.background_fade_s):
        await fx_seam.apply_writes(writes, **kwargs)


async def _set_group_config(msg: m.SetGroupConfig) -> None:
    from spectra.services import fx_seam
    with _fading(msg.background_fade_s):
        await fx_seam.set_virtual_config(msg.group, copy.deepcopy(msg.patch))


def _set_output_state(msg: m.SetOutputState) -> None:
    from fx import device_output
    for light in msg.lights:
        device_output.set_state(light, msg.state, color=msg.color, fade_s=msg.fade_s)


def _set_level(msg: m.SetLevel) -> None:
    from fx import device_output
    for light in msg.lights:
        device_output.set_level(light, msg.level, fade_s=msg.fade_s)


def _flash(msg: m.Flash) -> None:
    from fx import device_output
    for light in msg.lights:
        device_output.flash(light, color=msg.color, amount=msg.amount,
                            attack_s=msg.attack_s, hold_s=msg.hold_s,
                            decay_s=msg.decay_s)


def _clear_output(msg: m.ClearOutput) -> None:
    from fx import device_output
    if msg.lights is not None:
        for light in msg.lights:
            device_output.clear(light)
    elif msg.settled_only:
        device_output.prune()
    else:
        device_output.clear_all()
    if msg.withheld:
        device_output.clear_withheld()


def _set_suspension(msg: m.SetSuspension) -> None:
    from fx import device_output, pulse_modulation
    if msg.outputs:
        device_output.suspend(msg.suspended, scope=msg.lights)
    if msg.pulses:
        pulse_modulation.suspend(msg.suspended, scope=msg.groups)


def _set_steady_scale(msg: m.SetSteadyScale) -> None:
    from fx import device_output
    scales, default = dict(msg.scales), msg.default
    if not scales and default == 1.0:
        device_output.set_scale_provider(None)
    else:
        device_output.set_scale_provider(lambda light: scales.get(light, default))


def _set_pulse_mod(msg: m.SetPulseMod) -> None:
    from fx import pulse_modulation
    pulse_modulation.set_mod(msg.group, reactivity=msg.reactivity, floor=msg.floor,
                             ceiling=msg.ceiling, fade_s=msg.fade_s)


def _clear_pulse_mods(msg: m.ClearPulseMods) -> None:
    from fx import pulse_modulation
    if msg.groups is not None:
        for group in msg.groups:
            pulse_modulation.clear(group)
    elif msg.settled_only:
        pulse_modulation.prune()
    else:
        pulse_modulation.clear(None)


def _set_background_fade(msg: m.SetBackgroundFade) -> None:
    from fx import background_fade
    background_fade.set_default_s(msg.default_s)


def _set_gain_masks(msg: m.SetGainMasks) -> None:
    # apply_masks keeps the arrays it is handed and the renderer reads them
    # every frame; fresh lists make it build arrays nobody else holds.
    from fx import virtual_gain_mask
    virtual_gain_mask.apply_masks(
        {group: list(values) for group, values in msg.masks.items()})


def _recover_handover(msg: m.RecoverHandover) -> bool:
    from fx import light_ownership
    return bool(light_ownership.recover_stale_handover())


def _release_reply(result) -> m.ReleaseReply:
    return m.ReleaseReply(
        ok=True, ownership=_ownership(result.record),
        from_owner=result.from_world, verified=bool(result.verified),
        problems=tuple(result.problems),
        release_ping=m.plain_copy(result.release_ping))


@contextlib.contextmanager
def _ownership_errors():
    """The record's refusal under the port's own type, which a caller can
    catch without importing fx."""
    from fx import light_ownership
    try:
        yield
    except light_ownership.OwnershipError as exc:
        raise m.OwnershipRefused(str(exc)) from exc


async def _release(msg: m.Release) -> m.ReleaseReply:
    from spectra.services import release
    with _ownership_errors():
        result = await release.release_room(msg.reason)
    return _release_reply(result)


async def _save_light(msg: m.SaveLight) -> dict:
    from spectra.services import device_console
    config = copy.deepcopy(msg.config)
    if msg.light is None:
        return await device_console.create_device(msg.light_type, config)
    return await device_console.update_device(msg.light, config)


def _set_light_offset(msg: m.SetLightOffset) -> dict:
    from spectra.services import device_console
    return device_console.set_timing_offset_ms(msg.light, msg.timing_offset_ms)


def _set_group_categories(msg: m.SetGroupCategories) -> dict:
    from spectra.services import device_console
    return device_console.set_virtual_categories(msg.group, list(msg.categories))


def _create_category(msg: m.CreateCategory) -> dict:
    from spectra.services import device_console
    return device_console.create_device_category(
        msg.name,
        virtuals=list(msg.groups) if msg.groups is not None else None,
        effects=list(msg.effects) if msg.effects is not None else None,
        parent=msg.parent, role=msg.role)


def _rename_category(msg: m.RenameCategory) -> dict:
    from spectra.services import device_console
    return device_console.rename_device_category(msg.name, msg.new_name)


def _delete_category(msg: m.DeleteCategory) -> dict:
    from spectra.services import device_console
    return device_console.delete_device_category(msg.name)


#: message -> the call `apply_now` makes for it
_NOW: dict[type, Callable[[Any], Any]] = {
    m.SetOutputState: _set_output_state,
    m.SetLevel: _set_level,
    m.Flash: _flash,
    m.ClearOutput: _clear_output,
    m.SetSuspension: _set_suspension,
    m.SetSteadyScale: _set_steady_scale,
    m.SetPulseMod: _set_pulse_mod,
    m.ClearPulseMods: _clear_pulse_mods,
    m.SetBackgroundFade: _set_background_fade,
    m.RecoverHandover: _recover_handover,
    m.SetLightOffset: _set_light_offset,
    m.SetGroupCategories: _set_group_categories,
    m.CreateCategory: _create_category,
    m.RenameCategory: _rename_category,
    m.DeleteCategory: _delete_category,
}


class _PreparedTake:
    def __init__(self, msg: m.Take) -> None:
        from spectra.services import handover
        kwargs: dict = {"quiet": True} if msg.quiet else {}
        if msg.groups is not None:
            kwargs["scope"] = set(msg.groups)
        self._msg = msg
        self._sides = handover.production_sides(**kwargs)

    async def refusal(self) -> Optional[str]:
        from spectra.services import handover
        return await handover.readiness_refusal(self._msg.to_owner, self._sides)

    async def run(self) -> m.Ownership:
        from spectra.services import handover
        named = {name: value for name in ("switch", "request_id")
                 if (value := getattr(self._msg, name)) is not None}
        with _ownership_errors():
            record = await handover.run_handover(self._msg.to_owner, self._sides,
                                                 quiet=self._msg.quiet, **named)
        return _ownership(record)


class InProcessEngine:
    """EnginePort over the fx package running in this process."""

    def __init__(self, *, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], Awaitable[None]] = asyncio.sleep) -> None:
        self._clock = clock
        self._sleep = sleep
        self._facade_executor = None
        self._planned: set[asyncio.Task] = set()
        self._song: object = _UNTOLD
        self._scene: object = _UNTOLD
        self._marks: OrderedDict[str, None] = OrderedDict()
        self._marks_waiting: set[str] = set()
        self._refusals: deque[dict] = deque(maxlen=RECENT_REFUSALS_KEPT)
        self._looks: dict[str, m.Look] = {}
        self._record_seen: object = _UNTOLD
        self._record_names_engine = False
        self._record_switch: Optional[int] = None
        #: Told of each write this engine has taken: the message, what the
        #: direct face returned for it, and `direct` for that face. None
        #: for nobody. light_engine() points it at the kept state while
        #: this engine holds the lights with no mirror.
        self.taken: Optional[Callable[..., None]] = None

    @property
    def _executor(self):
        # Built on the first tween: show_output reaches the engine while the
        # services an executor imports are still loading.
        if self._facade_executor is None:
            from spectra.services import room_controls
            from spectra.services.fx_executor import FacadeExecutor
            self._facade_executor = FacadeExecutor(
                room_controls_load=lambda: room_controls.load_room_controls())
        return self._facade_executor

    # ── immediate reads ─────────────────────────────────────────────────────

    def owner(self) -> str:
        from fx import light_ownership
        return light_ownership.load().owner

    def ownership_record(self) -> dict:
        from fx import light_ownership
        return light_ownership.load().to_json()

    def begin_refusal(self, to_owner: str,
                      switch: Optional[int] = None) -> Optional[str]:
        from fx import light_ownership
        try:
            light_ownership.check_can_begin(to_owner, switch)
        except light_ownership.OwnershipError as exc:
            return str(exc)
        return None

    def categories(self) -> list[dict]:
        from fx import device_model
        return device_model.list_categories()

    def category_groups(self, category: str) -> list[str]:
        from fx import device_model
        return device_model.get_virtuals_for_category(category)

    def all_groups(self) -> list[str]:
        from fx import device_model
        return device_model.get_all_virtual_ids()

    def resolve_groups(self, groups: list[str], categories: list[str],
                       roles: list[str]) -> list[str]:
        from fx import device_model
        return device_model.resolve_scope(groups, categories, roles)

    async def lights(self) -> dict:
        from spectra.services import device_console
        return await device_console.list_devices()

    def running_lights(self) -> Optional[dict]:
        from spectra.services.live_host import live
        if live.host is None:
            return None
        # `is_online` is a method on fx.devices.Device, not a property.
        return {d.id: {"type": d.type, "online": bool(d.is_online())}
                for d in live.host.devices.values()}

    def running_effects(self) -> Optional[dict]:
        from spectra.services.live_host import live
        if live.host is None:
            return None
        return {str(vid): getattr(getattr(live.host.virtuals.get(vid),
                                          "active_effect", None), "type", None)
                for vid in list(live.host.virtuals)}

    def light_delay_s(self, light: str) -> float:
        from fx import device_timing
        return device_timing.delay_s(light)

    def background_fade_s(self) -> float:
        from fx import background_fade
        return background_fade.default_s()

    def output_state(self) -> dict:
        from fx import device_output
        return device_output.snapshot()

    def output_suspended(self) -> bool:
        from fx import device_output
        return device_output.suspended()

    def withheld_lights(self) -> list[str]:
        from fx import device_output
        return device_output.withheld()

    def pulse_changes(self) -> dict:
        from fx import pulse_modulation
        return pulse_modulation.snapshot()

    def gain_mask_stats(self) -> dict:
        from fx import virtual_gain_mask
        return virtual_gain_mask.stats()

    def light_flashing(self, light: str) -> bool:
        from fx import device_output
        target = device_output.target(light)
        return (target is not None and target.flash is not None
                and not target.flash.done(device_output.now()))

    def take_targets(self) -> tuple[str, ...]:
        from fx import light_ownership
        return tuple(light_ownership.WORLDS)

    def engine_holds(self) -> bool:
        """Whether the ownership record names the other engine. Asked on
        every reach for the lights, so the record is read again only when
        its file has changed. A stale answer cannot make two writers: the
        write seam reads the record itself before each write."""
        from fx import light_ownership
        path = light_ownership.OWNERSHIP_FILE
        try:
            stat = os.stat(path)
            seen = (str(path), stat.st_ino, stat.st_mtime_ns, stat.st_ctime_ns,
                    stat.st_size)
        except OSError:
            seen = (str(path), None)
        if seen != self._record_seen:
            self._record_seen = seen
            record = light_ownership.load()
            self._record_names_engine = record.owner == light_ownership.ENGINE
            self._record_switch = record.switch if self._record_names_engine else None
        return self._record_names_engine

    def engine_switch(self) -> Optional[int]:
        """The record's switch counter while it names the other engine, else
        None. Whoever records the other engine raises the counter, so each
        time the lights come to it has a number of its own, even when they
        left and came back between two questions."""
        self.engine_holds()
        return self._record_switch

    def facts(self) -> dict:
        from spectra.services.live_host import live
        return {"kind": "in-process", "live": bool(live.active),
                "starting": bool(live.assembling)}

    # ── direct writes ───────────────────────────────────────────────────────

    def _took(self, msg: m.Message, written: Any = None, *, direct: bool = False) -> None:
        if self.taken is None:
            return
        try:
            self.taken(msg, written, direct=direct)
        except Exception:                                # noqa: BLE001
            # The copy is for a later switch of engines: failing to keep
            # it must not cost today's show a write that has landed.
            logger.exception("engine port: could not keep a copy of %s", msg.KIND)

    async def apply(self, msg: m.Message) -> Any:
        _refuse_planned(msg)
        written = await self._apply(msg)
        self._took(msg, written, direct=True)
        return written

    async def _apply(self, msg: m.Message) -> Any:
        if isinstance(msg, m.SetEffects):
            return await _set_effects(msg)
        if isinstance(msg, m.MoveSettings):
            return await self._move(msg)
        if isinstance(msg, m.TellValues):
            return await self._executor.jump(msg.group, msg.effect_type,
                                             copy.deepcopy(msg.values))
        if isinstance(msg, m.SetGroupConfig):
            return await _set_group_config(msg)
        if isinstance(msg, m.Release):
            return await _release(msg)
        if isinstance(msg, m.SaveLight):
            return await _save_light(msg)
        raise TypeError(f"{type(msg).__name__} has no awaited direct call")

    async def _move(self, msg: m.MoveSettings) -> Optional[dict]:
        """The settings as written, the room's brightness applied."""
        params = copy.deepcopy(msg.params)
        if msg.glide_ms > 0 or msg.untweened:
            return await self._executor.glide(
                msg.group, msg.effect_type, params, msg.glide_ms)
        return await self._executor.jump(msg.group, msg.effect_type, params)

    def apply_now(self, msg: m.Message) -> Any:
        _refuse_planned(msg)
        call = _NOW.get(type(msg))
        if call is None:
            raise TypeError(f"{type(msg).__name__} has no immediate direct call")
        out = call(msg)
        self._took(msg)
        return out

    def follow_steady_scale(self, scale: Callable[[str], float]) -> None:
        from fx import device_output
        device_output.set_scale_provider(scale)

    def send_steady_scale(self, msg: m.SetSteadyScale) -> None:
        # This engine draws by the callable follow_steady_scale installed,
        # which reads the room every frame: the picture is only kept, for
        # the other engine to start from after a switch.
        self._took(msg)

    def prepare_take(self, msg: m.Take) -> _PreparedTake:
        return _PreparedTake(msg)

    # ── planned writes ──────────────────────────────────────────────────────

    def _timing_refusal(self, timing: m.Timing) -> Optional[m.Refusal]:
        """Why a planned write may not land now, against what NowPlaying
        last said. An engine never told checks neither song nor scene."""
        if self._song is not _UNTOLD and timing.song != self._song:
            return m.Refusal("other-song", f"planned for {timing.song!r}; "
                             f"{self._song!r} is playing")
        if (timing.scene is not None and self._scene is not _UNTOLD
                and timing.scene != self._scene):
            return m.Refusal("scene-gone", f"planned for scene {timing.scene!r}; "
                             f"{self._scene!r} is showing")
        return None

    async def _land(self, apply: Callable[[], Any]) -> m.WriteResult:
        try:
            out = apply()
            if asyncio.iscoroutine(out):
                await out
        except Exception as exc:
            return m.WriteResult(ok=False, refusal=_refusal(exc))
        return m.WriteResult(ok=True)

    async def _land_at(self, due: float, msg: m.Message, timing: m.Timing,
                       apply: Callable[[], Any]) -> m.WriteResult:
        kind = msg.KIND
        wait = due - self._clock()
        # A moment already past lands at once: late rather than never.
        if wait > 0:
            await self._sleep(wait)
        refusal = self._timing_refusal(timing)
        result = (m.WriteResult(ok=False, refusal=refusal) if refusal is not None
                  else await self._land(apply))
        if result.ok and timing.mark is not None:
            self._marks[timing.mark] = None
            while len(self._marks) > MARKS_KEPT:
                self._marks.popitem(last=False)
        if result.ok:
            # Landed, it is part of the look as an untimed write would be.
            self._took(dataclasses.replace(msg, timing=None))
        if not result.ok:
            self._refusals.append({
                "kind": kind, "code": result.refusal.code,
                "detail": result.refusal.detail, "song": timing.song,
                "scene": timing.scene, "mark": timing.mark, "due_steady_s": due})
            logger.warning("engine port: planned %s refused at its moment: %s (%s)",
                           kind, result.refusal.code, result.refusal.detail)
        return result

    async def _write(self, msg: m.Message, timing: Optional[m.Timing],
                     apply: Callable[[], Any]) -> m.WriteResult:
        if timing is None:
            result = await self._land(apply)
            if result.ok:
                self._took(msg)
            return result
        refusal = self._timing_refusal(timing)
        if refusal is None and (timing.mark in self._marks
                                or timing.mark in self._marks_waiting):
            refusal = m.Refusal("repeat-mark", f"mark {timing.mark!r} was already sent")
        if refusal is not None:
            return m.WriteResult(ok=False, refusal=refusal)
        if timing.mark is not None:
            self._marks_waiting.add(timing.mark)
        due = timing.due_steady_s(self._clock())
        task = asyncio.get_running_loop().create_task(
            self._land_at(due, msg, timing, apply), name=f"engine-port-{msg.KIND}")
        self._planned.add(task)
        task.add_done_callback(self._planned.discard)
        # On the task, not in it: a write cancelled before it first runs
        # never enters _land_at.
        task.add_done_callback(
            lambda _: self._marks_waiting.discard(timing.mark))
        return m.WriteResult(ok=True, due_steady_s=due)

    async def now_playing(self, msg: m.NowPlaying) -> m.WriteResult:
        self._song, self._scene = msg.song, msg.scene
        self._took(msg)
        return m.WriteResult(ok=True)

    async def wait_planned(self) -> list[m.WriteResult]:
        """Wait for every planned write in flight; their results."""
        tasks = list(self._planned)
        return list(await asyncio.gather(*tasks)) if tasks else []

    async def close(self) -> None:
        """Cancel every planned write that has not landed yet."""
        tasks = list(self._planned)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    # ── base writes ─────────────────────────────────────────────────────────

    async def set_effects(self, msg: m.SetEffects) -> m.WriteResult:
        return await self._write(msg, msg.timing, lambda: _set_effects(msg))

    def _check_reachable(self, group: str) -> None:
        """The executor returns silently in both cases here; a reply says so
        instead, because its caller may be in another process."""
        from fx import facade
        from spectra.services import fx_seam
        if not fx_seam.facade_host_ready():
            raise _Refused("not-ready", "the live stack is still starting or is down")
        if facade.out_of_scope(group):
            raise _Refused("out-of-scope", f"{group} is outside the active take scope")

    async def move_settings(self, msg: m.MoveSettings) -> m.WriteResult:
        async def apply() -> None:
            self._check_reachable(msg.group)
            await self._move(msg)
        return await self._write(msg, msg.timing, apply)

    async def tell_values(self, msg: m.TellValues) -> m.WriteResult:
        async def apply() -> None:
            self._check_reachable(msg.group)
            await self._executor.jump(msg.group, msg.effect_type,
                                      copy.deepcopy(msg.values))
        return await self._write(msg, msg.timing, apply)

    async def set_group_config(self, msg: m.SetGroupConfig) -> m.WriteResult:
        return await self._write(msg, msg.timing, lambda: _set_group_config(msg))

    async def set_group_active(self, msg: m.SetGroupActive) -> m.WriteResult:
        from spectra.services import fx_seam
        return await self._write(msg, None, lambda: fx_seam.set_virtual_active(
            msg.group, msg.active, persist=msg.persist))

    async def create_effect(self, msg: m.CreateEffect) -> m.WriteResult:
        from spectra.services import fx_seam
        return await self._write(msg, None, lambda: fx_seam.set_virtual_effect(
            msg.group, msg.effect_type, copy.deepcopy(msg.config)))

    async def set_output_state(self, msg: m.SetOutputState) -> m.WriteResult:
        return await self._write(msg, msg.timing, lambda: _set_output_state(msg))

    async def set_level(self, msg: m.SetLevel) -> m.WriteResult:
        return await self._write(msg, msg.timing, lambda: _set_level(msg))

    async def flash(self, msg: m.Flash) -> m.WriteResult:
        return await self._write(msg, msg.timing, lambda: _flash(msg))

    async def clear_output(self, msg: m.ClearOutput) -> m.WriteResult:
        return await self._write(msg, None, lambda: _clear_output(msg))

    async def set_suspension(self, msg: m.SetSuspension) -> m.WriteResult:
        return await self._write(msg, None, lambda: _set_suspension(msg))

    async def set_steady_scale(self, msg: m.SetSteadyScale) -> m.WriteResult:
        return await self._write(msg, None, lambda: _set_steady_scale(msg))

    async def set_pulse_mod(self, msg: m.SetPulseMod) -> m.WriteResult:
        return await self._write(msg, None, lambda: _set_pulse_mod(msg))

    async def clear_pulse_mods(self, msg: m.ClearPulseMods) -> m.WriteResult:
        return await self._write(msg, None, lambda: _clear_pulse_mods(msg))

    async def set_background_fade(self, msg: m.SetBackgroundFade) -> m.WriteResult:
        return await self._write(msg, None, lambda: _set_background_fade(msg))

    async def set_gain_masks(self, msg: m.SetGainMasks) -> m.WriteResult:
        return await self._write(msg, None, lambda: _set_gain_masks(msg))

    async def set_frame_caps(self, msg: m.SetFrameCaps) -> m.WriteResult:
        return m.WriteResult(ok=False, refusal=m.Refusal(
            "invalid", "this engine takes its frame caps from house lighting "
                       "in its own process, not from a message"))

    # ── base shows ──────────────────────────────────────────────────────────

    def _no_turn(self, show: str) -> m.BaseTurn:
        return m.BaseTurn(ok=False, show=show, yours=False,
                          refusal=m.Refusal("invalid", NO_BASE_SHOWS))

    async def offer_base(self, msg: m.OfferBase) -> m.BaseTurn:
        return self._no_turn(msg.show)

    async def renew_base(self, msg: m.RenewBase) -> m.BaseTurn:
        return self._no_turn(msg.show)

    async def drop_base(self, msg: m.DropBase) -> m.BaseTurn:
        return self._no_turn(msg.show)

    # ── the hold ────────────────────────────────────────────────────────────

    def _no_hold(self) -> m.HoldResult:
        return m.HoldResult(ok=False, refusal=m.Refusal("invalid", NO_HOLD))

    async def open_hold(self, msg: m.OpenHold) -> m.HoldResult:
        return self._no_hold()

    async def renew_hold(self, msg: m.RenewHold) -> m.HoldResult:
        return self._no_hold()

    async def draw_hold(self, msg: m.DrawHold) -> m.HoldResult:
        return self._no_hold()

    async def end_hold(self, msg: m.EndHold) -> m.HoldResult:
        return self._no_hold()

    async def get_hold(self, msg: m.GetHold) -> m.HoldResult:
        return self._no_hold()

    # ── take and release ────────────────────────────────────────────────────

    async def take(self, msg: m.Take) -> m.OwnershipReply:
        from spectra import config
        # The same latch POST /ownership/handover checks before anything moves.
        if not config.handover_armed():
            return m.OwnershipReply(
                ok=False, ownership=_current_ownership(),
                refusal=m.Refusal("not-armed", "handover not armed — the room "
                                  "changes hands only on the owner's word"))
        try:
            ownership = await self.prepare_take(msg).run()
        except Exception as exc:
            return m.OwnershipReply(ok=False, ownership=_current_ownership(),
                                    refusal=_refusal(exc))
        return m.OwnershipReply(ok=True, ownership=ownership, changed=True)

    async def release(self, msg: m.Release) -> m.ReleaseReply:
        try:
            return await _release(msg)
        except Exception as exc:
            return m.ReleaseReply(ok=False, ownership=_current_ownership(),
                                  refusal=_refusal(exc))

    async def recover_handover(self, msg: m.RecoverHandover) -> m.OwnershipReply:
        landed = _recover_handover(msg)
        return m.OwnershipReply(ok=True, ownership=_current_ownership(),
                                changed=landed)

    # ── light settings ──────────────────────────────────────────────────────

    async def _settings(self, call: Callable[[], Any]) -> m.SettingsResult:
        try:
            out = call()
            if asyncio.iscoroutine(out):
                out = await out
        except Exception as exc:
            return m.SettingsResult(ok=False, refusal=_refusal(exc))
        return m.SettingsResult(ok=True, result=m.plain_copy(out))

    async def get_lights(self, msg: m.GetLights) -> m.SettingsResult:
        from spectra.services import device_console
        return await self._settings(device_console.list_devices)

    async def get_settings(self, msg: m.GetSettings) -> m.SettingsResult:
        from spectra.services import device_console
        return await self._settings(device_console.stored_settings)

    async def save_light(self, msg: m.SaveLight) -> m.SettingsResult:
        return await self._settings(lambda: _save_light(msg))

    async def set_light_offset(self, msg: m.SetLightOffset) -> m.SettingsResult:
        return await self._settings(lambda: _set_light_offset(msg))

    async def set_group_categories(self, msg: m.SetGroupCategories) -> m.SettingsResult:
        return await self._settings(lambda: _set_group_categories(msg))

    async def create_category(self, msg: m.CreateCategory) -> m.SettingsResult:
        return await self._settings(lambda: _create_category(msg))

    async def rename_category(self, msg: m.RenameCategory) -> m.SettingsResult:
        return await self._settings(lambda: _rename_category(msg))

    async def delete_category(self, msg: m.DeleteCategory) -> m.SettingsResult:
        return await self._settings(lambda: _delete_category(msg))

    # ── reads ───────────────────────────────────────────────────────────────

    async def get_catalogue(self, msg: m.GetCatalogue) -> m.Catalogue:
        from fx import device_model
        categories = {}
        for c in device_model.list_categories():
            name = c.get("name")
            if not name:
                continue
            categories[name] = {
                "id": c.get("id"), "parent_id": c.get("parent_id"),
                "role": c.get("role"),
                "groups": list(c.get("virtuals") or []),
                "all_groups": device_model.get_virtuals_for_category(name),
                "effects": device_model.category_effect_options(name),
            }
        effects = {etype: {"params": device_model.effect_params(etype),
                           "pre_drop_looks": device_model.pre_drop_looks(etype)}
                   for etype in device_model.effect_types()}
        effect_sets = {name: tuple(sorted(value))
                       for name, value in vars(device_model).items()
                       if name.endswith("_EFFECTS")
                       and isinstance(value, (set, frozenset))}
        return m.Catalogue(categories=m.plain_copy(categories), effects=m.plain_copy(effects),
                           effect_sets=effect_sets,
                           all_groups=tuple(device_model.get_all_virtual_ids()))

    async def get_groups(self, msg: m.GetGroups) -> m.Groups:
        from spectra.services import fx_seam
        try:
            virtuals = await fx_seam.get_virtuals()
        except Exception as exc:
            return m.Groups(ok=False, refusal=_refusal(exc))
        if msg.groups is not None:
            virtuals = {g: virtuals[g] for g in msg.groups if g in virtuals}
        return m.Groups(ok=True, groups=m.plain_copy(virtuals))

    async def get_freshness(self, msg: m.GetFreshness) -> m.Freshness:
        from spectra.services.live_host import STALE_AFTER_S, live
        stale = msg.stale_after_s if msg.stale_after_s is not None else STALE_AFTER_S
        stall = live.render_stall(stale)
        return m.Freshness(live=live.active, fresh=stall is None,
                           stale_after_s=stale, groups=m.plain_copy(live.liveness(stale)),
                           stall=m.plain_copy(stall))

    async def get_status(self, msg: m.GetStatus) -> m.EngineStatus:
        from fx import (background_fade, device_output, device_timing, pulse_modulation,
                        virtual_gain_mask)
        from spectra.services import activation_report, fx_seam
        from spectra.services.live_host import live
        suspended_scope = device_output.suspended_scope()
        return m.EngineStatus(
            ownership=_current_ownership(),
            live=live.active,
            starting=bool(live.assembling),
            scope=tuple(sorted(live.scope)) if live.scope is not None else None,
            audio=m.plain_copy(live.audio_status()),
            output=m.plain_copy(device_output.snapshot()),
            withheld=device_output.withheld(),
            suspended=device_output.suspended(),
            suspended_lights=(tuple(sorted(suspended_scope))
                              if suspended_scope is not None else None),
            pulse_mods=m.plain_copy(pulse_modulation.snapshot()),
            light_delays_ms=m.plain_copy(device_timing.delays_ms()),
            background_fade_s=background_fade.default_s(),
            gain_masks=m.plain_copy(virtual_gain_mask.stats()),
            write_seam=m.plain_copy(fx_seam.stats()),
            activation=m.plain_copy(activation_report.status()),
            song=None if self._song is _UNTOLD else self._song,
            scene=None if self._scene is _UNTOLD else self._scene,
            planned_writes=len(self._planned),
            recent_refusals=tuple(self._refusals))

    # ── house looks ─────────────────────────────────────────────────────────

    async def keep_looks(self, msg: m.KeepLooks) -> m.LooksHeld:
        if msg.whole:
            self._looks = {}
        for key in msg.drop:
            self._looks.pop(key, None)
        for look in msg.looks:
            self._looks[look.key] = look
        return m.LooksHeld(ok=True, versions={key: look.version for key, look
                                              in sorted(self._looks.items())})

    async def get_looks(self, msg: m.GetLooks) -> m.Looks:
        keys = sorted(self._looks) if msg.keys is None else sorted(set(msg.keys))
        return m.Looks(looks=tuple(self._looks[k] for k in keys if k in self._looks))

    # ── feeds ───────────────────────────────────────────────────────────────

    async def watch_preview(self, msg: m.WatchPreview) -> AsyncIterator[m.PreviewFrame]:
        """Frames of the named groups while the live stack that was running
        when the feed opened keeps running. Only the newest frame per group
        is kept between reads, so a slow reader skips frames rather than
        falling behind."""
        import numpy as np
        from fx.events import Event
        from spectra.services.live_host import live
        host = live.host
        if host is None:
            return
        wanted = set(msg.groups)
        latest: dict[str, m.PreviewFrame] = {}
        arrived = asyncio.Event()

        # fx fires events onto the asyncio loop (call_soon_threadsafe), so
        # this runs on the loop thread and may touch `latest` directly.
        def on_update(event) -> None:
            if event.virtual_id not in wanted:
                return
            virtual = host.virtuals.get(event.virtual_id)
            rows = max(1, int(virtual.rows)) if virtual is not None else 1
            pixels = np.asarray(event.pixels)
            raw = np.ascontiguousarray(np.clip(pixels, 0, 255).astype(np.uint8)).tobytes()
            latest[event.virtual_id] = m.PreviewFrame(
                group=event.virtual_id, rows=rows, pixels=int(pixels.shape[0]),
                rgb_b64=base64.b64encode(raw).decode("ascii"),
                seen_steady_s=self._clock())
            arrived.set()

        remove = host.events.add_listener(on_update, Event.VIRTUAL_UPDATE)
        try:
            while live.host is host:
                try:
                    await asyncio.wait_for(arrived.wait(), FEED_RECHECK_S)
                except asyncio.TimeoutError:
                    continue
                arrived.clear()
                frames = list(latest.values())
                latest.clear()
                for frame in frames:
                    yield frame
        finally:
            remove()

    async def watch_sound(self, msg: m.WatchSound) -> AsyncIterator[m.SoundFrame]:
        """AV Sync's sound reference while the live audio hub that was open
        when the feed opened stays open: each captured block's centre time
        and log energy, computed exactly as av_sync_audio_ref does."""
        from spectra.services import av_sync_audio_ref
        from spectra.services.live_host import live
        hub = live.hub
        if hub is None:
            return
        sub = hub.subscribe("engine-port-sound",
                            max_blocks=av_sync_audio_ref.SUB_MAX_BLOCKS)
        try:
            while live.hub is hub:
                rate = float(getattr(hub, "sample_rate", 44100) or 44100)
                for stamp, block in sub.drain():
                    n = len(block)
                    yield m.SoundFrame(centre_steady_s=float(stamp) - 0.5 * n / rate,
                                       energy_db=av_sync_audio_ref.log_energy_db(block),
                                       samples=n)
                await asyncio.sleep(av_sync_audio_ref.PUMP_INTERVAL_S)
        finally:
            hub.unsubscribe(sub)

    async def watch_turn(self, msg: m.WatchTurn) -> AsyncIterator[m.BaseTurn]:
        """No turns to watch: the feed ends at once (NO_BASE_SHOWS)."""
        return
        yield
