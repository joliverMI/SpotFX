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

Spectra's reads come through here (the immediate reads below); its writes do
not yet. docs/agents/engine-port.md maps every message to the call it wraps.

This is the one module in spectra/engine_port allowed to import fx
(spectra/engine_port/fx_imports_allowed.txt).
"""
from __future__ import annotations

import asyncio
import base64
import copy
import logging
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
    elif isinstance(exc, light_ownership.OwnershipError):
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


def _plain(value: Any) -> Any:
    """`value` with numpy numbers and arrays turned into Python ones and
    tuples into lists; anything else is left for the message to refuse."""
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    if type(value).__module__ == "numpy":
        return value.tolist() if hasattr(value, "tolist") else value
    return value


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


class InProcessEngine:
    """EnginePort over the fx package running in this process."""

    def __init__(self, *, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], Awaitable[None]] = asyncio.sleep) -> None:
        from spectra.services.fx_executor import FacadeExecutor
        self._clock = clock
        self._sleep = sleep
        self._executor = FacadeExecutor()
        self._planned: set[asyncio.Task] = set()
        self._song: object = _UNTOLD
        self._scene: object = _UNTOLD
        self._marks: OrderedDict[str, None] = OrderedDict()
        self._marks_waiting: set[str] = set()
        self._refusals: deque[dict] = deque(maxlen=RECENT_REFUSALS_KEPT)
        self._looks: dict[str, m.Look] = {}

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

    async def _land_at(self, due: float, kind: str, timing: m.Timing,
                       apply: Callable[[], Any]) -> m.WriteResult:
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
            return await self._land(apply)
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
            self._land_at(due, msg.KIND, timing, apply), name=f"engine-port-{msg.KIND}")
        self._planned.add(task)
        task.add_done_callback(self._planned.discard)
        # On the task, not in it: a write cancelled before it first runs
        # never enters _land_at.
        task.add_done_callback(
            lambda _: self._marks_waiting.discard(timing.mark))
        return m.WriteResult(ok=True, due_steady_s=due)

    async def now_playing(self, msg: m.NowPlaying) -> m.WriteResult:
        self._song, self._scene = msg.song, msg.scene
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
        async def apply() -> None:
            from fx import background_fade
            from spectra.services import fx_seam
            writes = [{"virtual_id": w.group, "effect_type": w.effect_type,
                       "config": copy.deepcopy(w.config)} for w in msg.writes]
            program = copy.deepcopy(msg.program) if msg.program is not None else None
            if msg.background_fade_s is None:
                await fx_seam.apply_writes(writes, transition_ms=msg.transition_ms,
                                           cut=msg.cut, program=program)
                return
            with background_fade.fading(msg.background_fade_s):
                await fx_seam.apply_writes(writes, transition_ms=msg.transition_ms,
                                           cut=msg.cut, program=program)
        return await self._write(msg, msg.timing, apply)

    async def _tune(self, group: str, effect_type: str, params: dict,
                    glide_ms: int) -> None:
        """A glide over `glide_ms`, or a jump at 0, through the executor's
        own methods, which apply the room brightness."""
        from fx import facade
        from spectra.services import fx_seam
        # The executor returns silently in both cases below; the port says so
        # instead, because its caller may be in another process.
        if not fx_seam.facade_host_ready():
            raise _Refused("not-ready", "the live stack is still starting or is down")
        if facade.out_of_scope(group):
            raise _Refused("out-of-scope", f"{group} is outside the active take scope")
        params = copy.deepcopy(params)
        if glide_ms > 0:
            await self._executor.glide(group, effect_type, params, glide_ms)
        else:
            await self._executor.jump(group, effect_type, params)

    async def move_settings(self, msg: m.MoveSettings) -> m.WriteResult:
        return await self._write(msg, msg.timing, lambda: self._tune(
            msg.group, msg.effect_type, msg.params, msg.glide_ms))

    async def tell_values(self, msg: m.TellValues) -> m.WriteResult:
        return await self._write(msg, msg.timing, lambda: self._tune(
            msg.group, msg.effect_type, msg.values, 0))

    async def set_group_config(self, msg: m.SetGroupConfig) -> m.WriteResult:
        from spectra.services import fx_seam
        return await self._write(msg, msg.timing, lambda: fx_seam.set_virtual_config(
            msg.group, copy.deepcopy(msg.patch)))

    async def set_group_active(self, msg: m.SetGroupActive) -> m.WriteResult:
        from spectra.services import fx_seam
        return await self._write(msg, None, lambda: fx_seam.set_virtual_active(
            msg.group, msg.active, persist=msg.persist))

    async def create_effect(self, msg: m.CreateEffect) -> m.WriteResult:
        from spectra.services import fx_seam
        return await self._write(msg, None, lambda: fx_seam.set_virtual_effect(
            msg.group, msg.effect_type, copy.deepcopy(msg.config)))

    async def set_output_state(self, msg: m.SetOutputState) -> m.WriteResult:
        def apply() -> None:
            from fx import device_output
            for light in msg.lights:
                device_output.set_state(light, msg.state, color=msg.color,
                                        fade_s=msg.fade_s)
        return await self._write(msg, msg.timing, apply)

    async def set_level(self, msg: m.SetLevel) -> m.WriteResult:
        def apply() -> None:
            from fx import device_output
            for light in msg.lights:
                device_output.set_level(light, msg.level, fade_s=msg.fade_s)
        return await self._write(msg, msg.timing, apply)

    async def flash(self, msg: m.Flash) -> m.WriteResult:
        def apply() -> None:
            from fx import device_output
            for light in msg.lights:
                device_output.flash(light, color=msg.color, amount=msg.amount,
                                    attack_s=msg.attack_s, hold_s=msg.hold_s,
                                    decay_s=msg.decay_s)
        return await self._write(msg, msg.timing, apply)

    async def clear_output(self, msg: m.ClearOutput) -> m.WriteResult:
        def apply() -> None:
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
        return await self._write(msg, None, apply)

    async def set_suspension(self, msg: m.SetSuspension) -> m.WriteResult:
        def apply() -> None:
            from fx import device_output, pulse_modulation
            device_output.suspend(msg.suspended, scope=msg.lights)
            pulse_modulation.suspend(msg.suspended, scope=msg.groups)
        return await self._write(msg, None, apply)

    async def set_steady_scale(self, msg: m.SetSteadyScale) -> m.WriteResult:
        def apply() -> None:
            from fx import device_output
            scales, default = dict(msg.scales), msg.default
            if not scales and default == 1.0:
                device_output.set_scale_provider(None)
            else:
                device_output.set_scale_provider(lambda light: scales.get(light, default))
        return await self._write(msg, None, apply)

    async def set_pulse_mod(self, msg: m.SetPulseMod) -> m.WriteResult:
        def apply() -> None:
            from fx import pulse_modulation
            pulse_modulation.set_mod(msg.group, reactivity=msg.reactivity,
                                     floor=msg.floor, ceiling=msg.ceiling,
                                     fade_s=msg.fade_s)
        return await self._write(msg, None, apply)

    async def clear_pulse_mods(self, msg: m.ClearPulseMods) -> m.WriteResult:
        def apply() -> None:
            from fx import pulse_modulation
            if msg.groups is not None:
                for group in msg.groups:
                    pulse_modulation.clear(group)
            elif msg.settled_only:
                pulse_modulation.prune()
            else:
                pulse_modulation.clear(None)
        return await self._write(msg, None, apply)

    async def set_background_fade(self, msg: m.SetBackgroundFade) -> m.WriteResult:
        def apply() -> None:
            from fx import background_fade
            background_fade.set_default_s(msg.default_s)
        return await self._write(msg, None, apply)

    async def set_gain_masks(self, msg: m.SetGainMasks) -> m.WriteResult:
        # apply_masks keeps the arrays it is handed and the renderer reads
        # them every frame; fresh lists make it build arrays nobody else holds.
        def apply() -> None:
            from fx import virtual_gain_mask
            virtual_gain_mask.apply_masks(
                {group: list(values) for group, values in msg.masks.items()})
        return await self._write(msg, None, apply)

    # ── take and release ────────────────────────────────────────────────────

    async def take(self, msg: m.Take) -> m.OwnershipReply:
        from fx import light_ownership
        from spectra import config
        from spectra.services import handover
        # The same latch POST /ownership/handover checks before anything moves.
        if not config.handover_armed():
            return m.OwnershipReply(
                ok=False, ownership=_current_ownership(),
                refusal=m.Refusal("not-armed", "handover not armed — the room "
                                  "changes hands only on the owner's word"))
        kwargs: dict = {"quiet": True} if msg.quiet else {}
        if msg.groups is not None:
            kwargs["scope"] = set(msg.groups)
        try:
            sides = handover.production_sides(**kwargs)
            record = await handover.run_handover(light_ownership.SPECTRA, sides,
                                                 quiet=msg.quiet)
        except Exception as exc:
            return m.OwnershipReply(ok=False, ownership=_current_ownership(),
                                    refusal=_refusal(exc))
        return m.OwnershipReply(ok=True, ownership=_ownership(record), changed=True)

    async def release(self, msg: m.Release) -> m.ReleaseReply:
        from spectra.services import release
        try:
            result = await release.release_room(msg.reason)
        except Exception as exc:
            return m.ReleaseReply(ok=False, ownership=_current_ownership(),
                                  refusal=_refusal(exc))
        return m.ReleaseReply(
            ok=True, ownership=_ownership(result.record),
            from_owner=result.from_world, verified=bool(result.verified),
            problems=tuple(result.problems),
            release_ping=_plain(result.release_ping))

    async def recover_handover(self, msg: m.RecoverHandover) -> m.OwnershipReply:
        from fx import light_ownership
        landed = light_ownership.recover_stale_handover()
        return m.OwnershipReply(ok=True, ownership=_current_ownership(),
                                changed=bool(landed))

    # ── light settings ──────────────────────────────────────────────────────

    async def _settings(self, call: Callable[[], Any]) -> m.SettingsResult:
        try:
            out = call()
            if asyncio.iscoroutine(out):
                out = await out
        except Exception as exc:
            return m.SettingsResult(ok=False, refusal=_refusal(exc))
        return m.SettingsResult(ok=True, result=_plain(out))

    async def get_lights(self, msg: m.GetLights) -> m.SettingsResult:
        from spectra.services import device_console
        return await self._settings(device_console.list_devices)

    async def save_light(self, msg: m.SaveLight) -> m.SettingsResult:
        from spectra.services import device_console
        config = copy.deepcopy(msg.config)
        if msg.light is None:
            return await self._settings(
                lambda: device_console.create_device(msg.light_type, config))
        return await self._settings(
            lambda: device_console.update_device(msg.light, config))

    async def set_light_offset(self, msg: m.SetLightOffset) -> m.SettingsResult:
        from spectra.services import device_console
        return await self._settings(lambda: device_console.set_timing_offset_ms(
            msg.light, msg.timing_offset_ms))

    async def set_group_categories(self, msg: m.SetGroupCategories) -> m.SettingsResult:
        from spectra.services import device_console
        return await self._settings(
            lambda: device_console.set_virtual_categories(msg.group, list(msg.categories)))

    async def create_category(self, msg: m.CreateCategory) -> m.SettingsResult:
        from spectra.services import device_console
        return await self._settings(lambda: device_console.create_device_category(
            msg.name,
            virtuals=list(msg.groups) if msg.groups is not None else None,
            effects=list(msg.effects) if msg.effects is not None else None,
            parent=msg.parent, role=msg.role))

    async def rename_category(self, msg: m.RenameCategory) -> m.SettingsResult:
        from spectra.services import device_console
        return await self._settings(
            lambda: device_console.rename_device_category(msg.name, msg.new_name))

    async def delete_category(self, msg: m.DeleteCategory) -> m.SettingsResult:
        from spectra.services import device_console
        return await self._settings(
            lambda: device_console.delete_device_category(msg.name))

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
        return m.Catalogue(categories=_plain(categories), effects=_plain(effects),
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
        return m.Groups(ok=True, groups=_plain(virtuals))

    async def get_freshness(self, msg: m.GetFreshness) -> m.Freshness:
        from spectra.services.live_host import STALE_AFTER_S, live
        stale = msg.stale_after_s if msg.stale_after_s is not None else STALE_AFTER_S
        stall = live.render_stall(stale)
        return m.Freshness(live=live.active, fresh=stall is None,
                           stale_after_s=stale, groups=_plain(live.liveness(stale)),
                           stall=_plain(stall))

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
            audio=_plain(live.audio_status()),
            output=_plain(device_output.snapshot()),
            withheld=device_output.withheld(),
            suspended=device_output.suspended(),
            suspended_lights=(tuple(sorted(suspended_scope))
                              if suspended_scope is not None else None),
            pulse_mods=_plain(pulse_modulation.snapshot()),
            light_delays_ms=_plain(device_timing.delays_ms()),
            background_fade_s=background_fade.default_s(),
            gain_masks=_plain(virtual_gain_mask.stats()),
            write_seam=_plain(fx_seam.stats()),
            activation=_plain(activation_report.status()),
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
