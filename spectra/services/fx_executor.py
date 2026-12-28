"""The evolution engine's ONE execution seam — every glide and jump the S2
engine emits (drift legs, surge patches, colour jumps) passes through an
Executor. Three implementations, same surface:

  RecordingExecutor — the S2 PRODUCTION default. The engine is DARK against
      real lights until the S3 handover: calls are recorded (bounded log +
      modeled current values for the status surface) and go nowhere. No
      LedFX I/O of any kind lives behind this class.

  PortExecutor — what production runs when SPECTRA owns the lights: every
      glide, jump and told value goes to the engine through the engine port,
      and this side records what was written.

  RemoteExecutor — the same, while the ownership record names another
      engine: the port is then that engine's socket.

  FacadeExecutor — what the port lands those writes on, driving the shared
      library's tween engine through fx.facade.handle() (in-process, zero
      HTTP). A glide is ONE PUT per virtual per leg
      (transition_ms tween — numeric lerp, colour/gradient hue-arc at LUT
      level, mid-tween retarget without snap); a jump is a 1 ms tween,
      which the tween engine lands on the next render frame — the design's
      "in-place instant write" without touching the colour-recreation
      crossfade branch.

The engine never calls services/fx_seam (the S1 owner-Fire HTTP path) —
that seam belongs to explicit owner fires, not the autonomous engine.
"""
from __future__ import annotations

import time
from collections import deque
from typing import Any, Callable, Optional

from spectra.services import room_controls

JUMP_MS = 1            # a 1 ms tween lands next frame == an instant jump
HUE_BLEND = "hue"      # colours travel the wheel, never through grey
WRITE_LOG_LIMIT = 400  # bounded observability, oldest legs fall off

# Base Effect.CONFIG_SCHEMA fields (fx/effects/__init__.py:359-409) that are
# valid on ANY effect type — mirrors fx_seam._CARRY_FORWARD_KEYS.
_CARRY_FORWARD_KEYS = ("background_brightness", "brightness")


def _carry_forward_brightness(params: dict, current_effect: dict | None) -> dict:
    """Mirrors fx_seam._carry_forward_brightness — see that function's
    docstring for the mechanism. Applied here too because an engine
    glide/jump landing on a genuine type mismatch (some earlier write
    landed wrong; see _put's own comment) builds the same fresh instance
    and is subject to the identical schema-default flash."""
    prev_config = (current_effect or {}).get("config") or {}
    carried = {k: prev_config[k] for k in _CARRY_FORWARD_KEYS
              if k not in params and k in prev_config}
    return {**params, **carried} if carried else params


class ExecutorWrite(dict):
    """One recorded call. Plain dict subclass so status endpoints serialize
    it verbatim: {seq, at, kind, virtual_id, effect_type, params,
    duration_ms}."""


class RecordingExecutor:
    """Dark-mode executor: model, record, touch nothing."""

    mode = "recording"

    def __init__(self, clock=time.monotonic, *,
                room_controls_load: Callable[[], room_controls.RoomControlState]
                    | None = None) -> None:
        self._clock = clock
        self._seq = 0
        self._room_controls_load = (room_controls_load
                                    or room_controls.load_room_controls)
        self.writes: deque[ExecutorWrite] = deque(maxlen=WRITE_LOG_LIMIT)
        # Modeled value per virtual/param: jumps land immediately, glides are
        # modeled at their target (legs land by the next leg — display truth,
        # not render truth, which only exists behind the facade).
        self.current: dict[str, dict[str, Any]] = {}

    def _room_scaled(self, params: dict[str, Any]) -> dict[str, Any]:
        """OVERRIDE-BLEND-adjacent room control: the brightness-multiplier
        equivalent (room_controls.RoomControlState.brightness_multiplier)
        scales brightness/background_brightness UNIFORMLY at this one write
        seam — never the caller's own baseline bookkeeping, which stays at
        the authored (unscaled) level."""
        return room_controls.apply_brightness(
            params, self._room_controls_load().brightness_multiplier)

    def _record(self, kind: str, virtual_id: str, effect_type: str,
                params: dict[str, Any], duration_ms: int) -> None:
        self._seq += 1
        self.writes.append(ExecutorWrite(
            seq=self._seq, at=self._clock(), kind=kind, virtual_id=virtual_id,
            effect_type=effect_type, params=dict(params),
            duration_ms=duration_ms))
        self.current.setdefault(virtual_id, {}).update(params)

    async def glide(self, virtual_id: str, effect_type: str,
                    params: dict[str, Any], duration_ms: int) -> Optional[dict]:
        """Tween `params` over `duration_ms`; the values as written, or None
        when there was nothing to write."""
        if not params:
            return None
        params = self._room_scaled(params)
        self._record("glide", virtual_id, effect_type, params, duration_ms)
        return params

    async def jump(self, virtual_id: str, effect_type: str,
                   params: dict[str, Any]) -> Optional[dict]:
        if not params:
            return None
        params = self._room_scaled(params)
        self._record("jump", virtual_id, effect_type, params, JUMP_MS)
        return params

class FacadeExecutor(RecordingExecutor):
    """Real executor: same record/model discipline, plus the actual tween
    PUT through the in-process facade. Raises on a facade error status —
    the engine's supervisor logs it; silence would hide a dead write path
    (the write-plane lesson)."""

    mode = "facade"

    async def _put(self, virtual_id: str, effect_type: str,
                   params: dict[str, Any], duration_ms: int) -> None:
        from fx import facade
        from spectra.services import fx_seam
        if not fx_seam.facade_host_ready():
            # The live stack is still starting (or no host is installed):
            # writing would make the facade start an EMPTY host of its own
            # (fx_seam's "A WRITE NEVER STARTS A HOST"). The engine still
            # models the write; nothing reaches a fixture, logged once.
            return
        if facade.out_of_scope(virtual_id):
            # Outside a scoped take (fx/VENDOR.md #42): the engine still
            # models it, nothing is written — writing would be refused, and
            # a refusal here would kill the glide burst for in-scope ones.
            return
        from spectra.services import room_effects
        subs = room_effects.redirect_targets(virtual_id)
        if subs:
            # A room effect has this carrier off the air; its substitutes
            # render the show for it (room_effects D2, fx_seam's twin).
            room_effects.note_redirected(virtual_id, effect_type, params)
            for sub in subs:
                await self._put(sub, effect_type, params, duration_ms)
            return
        current = (await self._current_effect(facade, virtual_id)
                   if duration_ms > 0 else None)
        current_type = (current or {}).get("type")
        if duration_ms > 0 and current_type is not None \
                and current_type != effect_type:
            # fx/facade.py's stale-tween-PUT guard (447-461) silently drops
            # a combined type-switch+transition PUT — a blend only makes
            # sense between two states of the SAME effect. Land the switch
            # instantly first (params here may be a partial patch rather
            # than the full effect config — an engine glide/jump is only
            # meant to tune an ALREADY-active effect's params, so a genuine
            # type mismatch here means some earlier write already landed
            # wrong; any unspecified params fall back to the new effect's
            # own schema defaults, and self-correct on the next write —
            # EXCEPT background_brightness/brightness, carried forward from
            # the current effect instead, same as fx_seam's scene-fire path).
            params = _carry_forward_brightness(params, current)
            resp = await facade.handle(
                "PUT", f"/api/virtuals/{virtual_id}/effects",
                json={"type": effect_type, "config": dict(params)})
        else:
            resp = await facade.handle(
                "PUT", f"/api/virtuals/{virtual_id}/effects",
                json={"type": effect_type, "config": dict(params),
                      "transition_ms": duration_ms, "easing": "linear",
                      "transition_blend": HUE_BLEND})
        resp.raise_for_status()

    @staticmethod
    async def _current_effect(facade, virtual_id: str) -> dict | None:
        """Mirrors fx_seam._current_effect — read-only GET, no write-plane
        effect. Unknown (GET fails) reads as None so the write still goes
        out as a single PUT and reports the real error, unchanged from
        today."""
        resp = await facade.handle("GET", f"/api/virtuals/{virtual_id}")
        if resp.status_code != 200:
            return None
        return resp.json().get(virtual_id, {}).get("effect") or None

    async def glide(self, virtual_id: str, effect_type: str,
                    params: dict[str, Any], duration_ms: int) -> Optional[dict]:
        if not params:
            return None
        params = self._room_scaled(params)
        await self._put(virtual_id, effect_type, params, duration_ms)
        self._record("glide", virtual_id, effect_type, params, duration_ms)
        return params

    async def jump(self, virtual_id: str, effect_type: str,
                   params: dict[str, Any]) -> Optional[dict]:
        if not params:
            return None
        params = self._room_scaled(params)
        await self._put(virtual_id, effect_type, params, JUMP_MS)
        self._record("jump", virtual_id, effect_type, params, JUMP_MS)
        return params


class PortExecutor(RecordingExecutor):
    """The live engine's executor: every glide, jump and told value goes to
    the engine through the port, which applies the room's brightness and
    writes it. This side keeps the model and the record of what was written."""

    mode = "facade"

    async def _send(self, kind: str, virtual_id: str, effect_type: str,
                    params: dict[str, Any], duration_ms: int) -> None:
        from spectra.engine_port import light_engine, messages as m
        params = m.plain_copy(params)
        if kind == "tell":
            written = await light_engine().apply(
                m.TellValues(virtual_id, effect_type, params))
            kind = "jump"
        else:
            written = await light_engine().apply(m.MoveSettings(
                virtual_id, effect_type, params,
                glide_ms=duration_ms if kind == "glide" else 0,
                untweened=kind == "glide" and duration_ms == 0))
        self._record(kind, virtual_id, effect_type, written, duration_ms)

    async def glide(self, virtual_id: str, effect_type: str,
                    params: dict[str, Any], duration_ms: int) -> None:
        if params:
            await self._send("glide", virtual_id, effect_type, params, duration_ms)

    async def jump(self, virtual_id: str, effect_type: str,
                   params: dict[str, Any]) -> None:
        if params:
            await self._send("jump", virtual_id, effect_type, params, JUMP_MS)

    async def tell(self, virtual_id: str, effect_type: str,
                   values: dict[str, Any]) -> None:
        if values:
            await self._send("tell", virtual_id, effect_type, values, JUMP_MS)


class RemoteExecutor(PortExecutor):
    """The music program's executor while the ownership record names
    another engine (engine.go_remote): the same writes, which the port then
    carries to that engine. The engine in this process stays dark."""

    mode = "remote"

    async def _send(self, kind: str, virtual_id: str, effect_type: str,
                    params: dict[str, Any], duration_ms: int) -> None:
        from spectra.engine_port import RemoteEngine, light_engine
        if isinstance(light_engine(), RemoteEngine):
            await super()._send(kind, virtual_id, effect_type, params, duration_ms)
            return
        # The record has just left the other engine and nothing has put the
        # music program on this process's engine yet: on paper, as dark.
        self._record("jump" if kind == "tell" else kind, virtual_id, effect_type,
                     self._room_scaled(params), duration_ms)


async def tell(executor, virtual_id: str, effect_type: str,
               values: dict[str, Any]) -> None:
    """Tell an effect its values through `executor`. An executor that only
    knows glide and jump is told by a jump, which lands the same way."""
    await getattr(executor, "tell", executor.jump)(virtual_id, effect_type, values)
