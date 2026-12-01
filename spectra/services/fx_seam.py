"""SPECTRA's ONE write seam — every live write or read of the lights passes
through this module (apply_writes / get_virtuals / set_virtual_config),
nothing else in spectra/ performs LedFX I/O (spectra/services/ledfx_release.py
is the one documented exception, and only for the post-release cleanup path,
which must reach LedFX even after ownership has already moved to
"released" — see that module's own docstring).

S3: the transport is routed by the LIGHT OWNERSHIP RECORD
(fx/light_ownership.py), enforced here — in the write path — not by
convention:

  spot-effects owns   HTTP PUTs to the external LedFX service (the S1
                      behavior): the owner's Fire button writing through the
                      one process that drives the devices. Not a second
                      writer — LedFX is the writer.
  spectra owns        in-process PUTs through fx.facade into the live host
                      the handover activated. Zero HTTP.
  handing-over        REFUSED. During the switch nobody writes; the API
                      surfaces the error to the owner instead of racing the
                      handover.
  released            REFUSED — the panic handle (fx.light_ownership.
                      RELEASED). Fires stay refused until the way-back
                      handover lands.

A WRITE NEVER STARTS A HOST (2026-10-06, the deploy that came back with 0 of
5 virtuals up). `fx.facade.handle` lazily starts a fresh FxHost on the
DEFAULT config dir when none is installed — right for spot-effects'
in-process switch, fatal here: while a resume or take is still assembling
the live stack (`live.assembling`, the facade host not yet installed), a
trigger crossing on the playing song sent a scene write through this module,
the facade started an EMPTY host (0 devices) and the real stack then loaded
every virtual against an empty device registry. So with SPECTRA owning, every
primitive here first asks `facade_host_ready()` and, while the stack is
starting or no host is installed, REFUSES with `HostNotReady` — a
HandoverInProgress, because to every caller it is the same thing: the room
is not ready to take a write yet. Logged once per episode, not per write.
fx_executor.FacadeExecutor and device_console carry the same check.

Bounded concurrency + a hard per-request deadline carry the write-plane
lesson (the 2026-08-12 outage was leaked slots parking calls forever).

Tests never call this module (dry_run stops at the compiler).
"""
from __future__ import annotations

import asyncio
import logging
from typing import Optional

import httpx

from fx import device_model, light_ownership
from spectra import config

logger = logging.getLogger(__name__)

REQUEST_DEADLINE_S = 10.0
MAX_IN_FLIGHT = 4

_slots = asyncio.Semaphore(MAX_IN_FLIGHT)

# Liveness blind spot (spectra-room-fault-diagnosis, 2026-08-14): frame
# freshness alone can't tell "streaming the wrong effect" apart from healthy
# — it only proves the render loop pushed A frame. This is additive
# observability for the case the fix above now handles instead of hiding:
# a requested type switch that would have hit fx/facade.py's stale-tween-PUT
# drop. Not a health signal on its own (a switch landing correctly is
# expected, ordinary traffic) — surfaced on /spectra/api/liveness for a human
# to notice a virtual that's switching types unusually often.
_type_switches_landed = 0
_last_type_switch: dict | None = None
#: Scene writes skipped because their virtual lies outside a scoped take.
_out_of_scope_skipped = 0
#: First effects set by `_seed_effect` below — a virtual that had none.
_first_effects_set = 0


def stats() -> dict:
    return {"type_switches_landed": _type_switches_landed,
            "last_type_switch": _last_type_switch,
            "out_of_scope_skipped": _out_of_scope_skipped,
            "first_effects_set": _first_effects_set}


#: The refusal an effect UPDATE gets when it is addressed to a virtual that
#: has never had an effect — fx/facade.py::_effects_put's first guard, which
#: the fork's own PUT shares. A NEWLY REGISTERED device is born in exactly
#: that state: device_console.create_device makes the device and the virtual
#: that renders onto it, and nothing gives that virtual an effect.
#:
#: Found live, 2026-11-30. A new 100-LED WLED was registered and then added
#: to the Strips category; every scene with a Strips entry resolves that
#: category afresh, so the next fire addressed the new strip — and came back
#: "Virtual holiday-strip has no active effect". Because the write loop
#: raise_for_status()es each write in turn, that refusal also took down the
#: writes QUEUED AFTER it: the strips lit, and the single-colour write that
#: follows them (his porch rail and dining table) was never sent. A fixture
#: that has never been painted must not be able to fail a whole scene fire.
_NO_EFFECT_REFUSAL = "has no active effect"


def _refuses_for_no_effect(resp) -> bool:
    """True only for that one refusal. Deliberately narrow: every other
    failure is a real error and must still raise exactly as it did before —
    over HTTP that is `_raise_for_failed_body` below, not `raise_for_status`
    alone (see its own docstring for why).

    The two transports carry the SAME body shape
    ({"status": "failed", "payload": {"type": "error", "reason": ...}}) at
    DIFFERENT status codes. The in-process facade's `_invalid` (fx/
    facade.py) answers 400. The real external LedFX server's
    `invalid_request` (ledfx/api/__init__.py) defaults its `resp_code` to
    200 "so that snackbar works" — so over HTTP (spot-effects owning) this
    exact refusal arrives as an ordinary 200 with a failed body, where
    `resp.raise_for_status()` never raises and the write silently vanished.
    Both codes are checked here; a 200 additionally requires the body's own
    `status` to read "failed", so an ordinary successful 200 is never
    mistaken for this."""
    status_code = getattr(resp, "status_code", None)
    if status_code not in (400, 200):
        return False
    try:
        body = resp.json()
    except Exception:                                    # noqa: BLE001
        return False                                     # not JSON: not this
    if not isinstance(body, dict):
        return False
    if status_code == 200 and body.get("status") != "failed":
        return False                                     # an ordinary 200 success
    payload = body.get("payload")
    reason = ((payload.get("reason") if isinstance(payload, dict) else None)
              or body.get("reason") or "")
    return _NO_EFFECT_REFUSAL in str(reason)


def _raise_for_failed_body(resp) -> None:
    """`resp.raise_for_status()` alone is not enough over the HTTP
    transport: the real external LedFX server defaults EVERY
    `invalid_request` failure's `resp_code` to 200 "so that snackbar works"
    (ledfx/api/__init__.py), not just the one refusal
    `_refuses_for_no_effect` recognizes — e.g. a write addressed to a
    virtual id LedFX no longer has comes back "Virtual with ID {id} not
    found" at HTTP 200 too. Without this, that failure would raise_for_status
    as a no-op and the write would silently vanish exactly like the bug this
    module exists to end, just for a different reason. Call AFTER
    `_refuses_for_no_effect` has already ruled out the one recognized
    exception that calls `_seed_effect` instead of raising."""
    resp.raise_for_status()
    if getattr(resp, "status_code", None) != 200:
        return
    try:
        body = resp.json()
    except Exception:                                    # noqa: BLE001
        return                                           # not JSON: nothing to check
    if not isinstance(body, dict) or body.get("status") != "failed":
        return
    payload = body.get("payload")
    reason = ((payload.get("reason") if isinstance(payload, dict) else None)
              or body.get("reason") or "failed")
    raise RuntimeError(f"fx seam: LedFX refused the write: {reason}")


async def _seed_effect(w: dict) -> None:
    """Give a virtual with no effect its first one, so the write that was
    refused actually lands. The CREATE (`set_virtual_effect`, a POST) is the
    only call that can — an UPDATE has nothing to update. No transition is
    passed: a first write has no previous state to blend from, so it is an
    instant set, the same thing a 0 ms entry ramp already does. Raises on
    failure, like every other write here."""
    global _first_effects_set
    body = _body(w, 0)
    await set_virtual_effect(w["virtual_id"], body["type"], body["config"])
    _first_effects_set += 1
    logger.info("fx seam: %s had no effect yet — set %s on it rather than "
                "failing the fire", w["virtual_id"], body["type"])


class HandoverInProgress(RuntimeError):
    """Raised when a fire arrives while the room is changing hands."""


class RoomReleased(RuntimeError):
    """Raised when a fire arrives while the room is released to Home
    Assistant (the panic handle) — refused until the way-back handover
    lands."""


class HostNotReady(HandoverInProgress):
    """Raised when a write arrives while SPECTRA owns the room but its live
    stack is still starting (or no facade host is installed) — refused, so
    the facade never starts an empty host of its own (module docstring)."""


_not_ready_logged = False


def facade_host_ready() -> bool:
    """True when the facade has the live stack's host installed and the
    stack is not mid-assembly — the only state in which an in-process write
    may reach fx.facade.handle without it starting a host of its own. Logs
    once when it turns False, and once when it recovers."""
    global _not_ready_logged
    from fx import facade
    from spectra.services.live_host import live
    ready = (getattr(facade, "_host", None) is not None
             and not getattr(live, "assembling", False))
    if not ready and not _not_ready_logged:
        _not_ready_logged = True
        logger.warning("fx seam: the live stack is still starting (or no host "
                       "is installed) — in-process writes are refused until it "
                       "is up, so the facade never starts a host of its own")
    elif ready and _not_ready_logged:
        _not_ready_logged = False
        logger.info("fx seam: the live stack is up — in-process writes resume")
    return ready


def _require_owner() -> str:
    """The owner to route THIS call through, or raise the same refusal
    apply_writes always has — a single place so every new primitive added
    here (get_virtuals, set_virtual_config, ...) refuses identically rather
    than re-deriving the branch."""
    owner = light_ownership.load().owner
    if owner == light_ownership.SPECTRA:
        if not facade_host_ready():
            raise HostNotReady(
                "the live stack is still starting — writes are refused until "
                "it is up")
        return owner
    if owner == light_ownership.SPOT_EFFECTS:
        return owner
    if owner == light_ownership.RELEASED:
        raise RoomReleased(
            "room released to Home Assistant — fires are refused until the "
            "way-back handover lands")
    raise HandoverInProgress(
        "light handover in progress — fires are refused until it lands")


async def apply_writes(writes: list[dict], *, transition_ms: int = 0,
                       cut: bool = False,
                       program: Optional[dict] = None) -> None:
    """Send compiled writes as effect switches over the transport the
    ownership record grants. Raises on the first hard failure — the API
    surfaces it to the owner instead of half-applying a scene silently.

    transition_ms > 0 is the OVERRIDE BLEND entry-ramp equivalent
    (SceneV2.entry_ramp_ms): writes blend in (hue-arc for colour) instead of
    landing as an instant switch. 0 (the default) is today's unchanged
    instant-jump behaviour.

    cut=True is THE ONE-CALL HARD CUT (the drop-led scene switch, spectra/
    services/drop_switch.py; fx/VENDOR.md #63): every write lands instantly
    AND an effect-type switch skips the virtual's own stored crossfade
    (his live matrices carry Add / 0.5 s, which every ordinary scene change
    still rides) for THIS write only. In-process only — the external LedFX
    (spot-effects owning) has no such flag, so there a cut lands as an
    ordinary instant switch over the stored blend, and says so in the log.

    program (a dict, room_controls.transition_program_request) asks every
    effect-TYPE switch in this fire for a THEMATIC TRANSITION PROGRAM in
    place of the virtual's stored crossfade (fx/effects/transition_
    program.py; transitions-drop plan phase 3). The facade honours it only
    for a registered (outgoing, incoming) pair; every other switch rides
    exactly the path it would have. In-process only, like the cut. None —
    every caller that does not name one — is the unchanged path."""
    owner = _require_owner()
    if owner == light_ownership.SPECTRA:
        if program is not None:
            await _apply_via_facade(writes, 0 if cut else transition_ms,
                                    cut=cut, program=program)
        else:
            await _apply_via_facade(writes, 0 if cut else transition_ms,
                                    cut=cut)
    else:
        if program is not None:
            logger.info("fx seam: a transition program was asked for but "
                        "the external LedFX owns the lights — it lands over "
                        "the virtual's stored crossfade")
        if cut:
            logger.info("fx seam: a hard cut was asked for but the external "
                        "LedFX owns the lights — it lands over the virtual's "
                        "stored crossfade")
        await _apply_via_http(writes, 0 if cut else transition_ms)


async def get_virtuals() -> dict:
    """GET the live virtuals map ({id: {config, effect: {type, config},
    ...}}) over the transport the ownership record grants — same routing as
    apply_writes, for callers that need to READ current state rather than
    write an effect (spectra/services/dark_light.py: snapshotting a
    background before locking it, confirming a lock/unlock landed)."""
    owner = _require_owner()
    if owner == light_ownership.SPECTRA:
        from fx import facade
        resp = await facade.handle("GET", "/api/virtuals")
        resp.raise_for_status()
    else:
        async with httpx.AsyncClient(base_url=config.ledfx_url(),
                                     timeout=REQUEST_DEADLINE_S) as client:
            async with _slots:
                resp = await client.get("/api/virtuals")
            resp.raise_for_status()
    return resp.json().get("virtuals", {})


async def set_virtual_config(virtual_id: str, patch: dict) -> None:
    """POST a partial virtual-config merge (e.g. {"dark_lock": bool}) — the
    device-level config PATCH, distinct from apply_writes' effect PUT — over
    the transport the ownership record grants. Raises on failure, same
    contract as apply_writes."""
    owner = _require_owner()
    if owner == light_ownership.SPECTRA:
        from fx import facade
        resp = await facade.handle(
            "POST", "/api/virtuals", json={"id": virtual_id, "config": patch})
        resp.raise_for_status()
    else:
        async with httpx.AsyncClient(base_url=config.ledfx_url(),
                                     timeout=REQUEST_DEADLINE_S) as client:
            async with _slots:
                resp = await client.post(
                    "/api/virtuals", json={"id": virtual_id, "config": patch})
            resp.raise_for_status()


async def set_virtual_active(virtual_id: str, active: bool,
                             *, persist: bool = True) -> None:
    """PUT a virtual's ACTIVE flag over the transport the ownership record
    grants — the flag itself, distinct from `apply_writes`' effect PUT and
    from `set_virtual_config`'s device-config merge.

    Added for the room mapping run, which has to bring a fixture's own
    strip up for the capture when the room's carrier stands in front of it
    inactive (spectra/services/room_mapping.py's ACTIVATION section is the
    binding statement, including that the run restores what it found).
    Raises on failure, same contract as apply_writes: a capture that
    believes it activated something it did not would photograph a dark
    fixture and store the result.

    `persist=True` (the default) stores the LIVE active state — the settled
    end-state every ordinary caller means. `persist=False` activates/
    deactivates the virtual LIVE but STORES it inactive (`active: false`)
    regardless: the TRANSIENT activation a capture run or a room effect
    gives a copy-target device-virtual, whose stored config must never be
    able to bring it up on the next load (an absent `active` beside a stored
    effect loads as active, so it is an explicit false, never a skipped
    write) or it evicts the copy-mapped carrier (fx/facade.py
    `_virtual_put_active`, fx/VENDOR.md #37). Only meaningful on the facade
    (spectra-owns) path, which is the only one a sub-device capture ever
    uses."""
    owner = _require_owner()
    if owner == light_ownership.SPECTRA:
        from fx import facade
        # `persist` is understood only by the facade handler; the external
        # LedFX PUT takes just `active`.
        resp = await facade.handle(
            "PUT", f"/api/virtuals/{virtual_id}",
            json={"active": bool(active), "persist": bool(persist)})
        resp.raise_for_status()
    else:
        async with httpx.AsyncClient(base_url=config.ledfx_url(),
                                     timeout=REQUEST_DEADLINE_S) as client:
            async with _slots:
                resp = await client.put(f"/api/virtuals/{virtual_id}",
                                        json={"active": bool(active)})
            resp.raise_for_status()


async def set_virtual_effect(virtual_id: str, effect_type: str,
                             effect_config: dict) -> None:
    """POST an effect onto a virtual — the CREATE, which `apply_writes`'
    PUT cannot do (the facade's own effects PUT refuses a virtual with no
    active effect). Same routing and the same raise-on-failure contract;
    also for the mapping run's activation of an idle strip."""
    owner = _require_owner()
    payload = {"type": effect_type, "config": dict(effect_config or {})}
    if owner == light_ownership.SPECTRA:
        from fx import facade
        resp = await facade.handle(
            "POST", f"/api/virtuals/{virtual_id}/effects", json=payload)
        resp.raise_for_status()
    else:
        async with httpx.AsyncClient(base_url=config.ledfx_url(),
                                     timeout=REQUEST_DEADLINE_S) as client:
            async with _slots:
                resp = await client.post(
                    f"/api/virtuals/{virtual_id}/effects", json=payload)
            resp.raise_for_status()


def _compose_room_effect(w: dict) -> dict:
    """Apply the room-effects layer's per-emitter gain to one write, on its
    way out — the ONE place a running Dim Wave composes with whatever the
    show is doing (spectra/services/room_effects.py's docstring is the
    binding statement).

    Identity by construction when nothing is running: room_effects.compose
    returns the caller's own dict object back, so the seam's normal path is
    byte-identical to before this feature existed. A write the layer issued
    ITSELF carries `room_effect` and is left alone — it already has the gain
    in it, and scaling it twice would square the wave."""
    if w.get("room_effect"):
        return w
    from spectra.services import room_effects
    cfg = room_effects.compose(w["virtual_id"], w.get("effect_type") or "",
                               w["config"])
    return w if cfg is w["config"] else {**w, "config": cfg}


def _redirect_room_effect(writes: list[dict]) -> list[dict]:
    """While a room effect has a carrier OFF THE AIR (its substitutes hold
    the device), a show write addressed to that carrier lands on the
    substitutes instead — writing the carrier itself would take the facade's
    activate-on-write repair (#29) and evict the substitutes mid-wave
    (spectra/services/room_effects.py, D2). Identity when nothing is
    displaced."""
    from spectra.services import room_effects
    out: list[dict] = []
    for w in writes:
        subs = None if w.get("room_effect") else \
            room_effects.redirect_targets(w["virtual_id"])
        if not subs:
            out.append(w)
            continue
        room_effects.note_redirected(w["virtual_id"], w["effect_type"],
                                     w["config"])
        out.extend({**w, "virtual_id": v} for v in subs)
    return out


def _body(w: dict, transition_ms: int = 0, cut: bool = False,
          program: Optional[dict] = None) -> dict:
    w = _compose_room_effect(w)
    body = {
        "type": w["effect_type"],
        "config": device_model.round_int_params(w["effect_type"], w["config"]),
    }
    if cut:
        body["cut"] = True
    if program is not None:
        body["program"] = dict(program)
    if transition_ms > 0:
        # Same tween shape fx_executor uses for glides — hue-arc blend,
        # never through grey, never a colour-recreation crossfade.
        body["transition_ms"] = transition_ms
        body["transition_blend"] = "hue"
        body["easing"] = "linear"
    return body


async def _apply_via_http(writes: list[dict], transition_ms: int = 0) -> None:
    async with httpx.AsyncClient(base_url=config.ledfx_url(),
                                 timeout=REQUEST_DEADLINE_S) as client:
        for w in writes:
            async with _slots:
                resp = await client.put(
                    f"/api/virtuals/{w['virtual_id']}/effects",
                    json=_body(w, transition_ms))
            if _refuses_for_no_effect(resp):
                await _seed_effect(w)
                continue
            _raise_for_failed_body(resp)
    logger.info("fx seam: %d writes applied via %s", len(writes),
                config.ledfx_url())


# Base Effect.CONFIG_SCHEMA fields (fx/effects/__init__.py:359-409) that are
# valid on ANY effect type — unlike an effect-specific param, which
# genuinely shouldn't leak across a type switch.
_CARRY_FORWARD_KEYS = ("background_brightness", "brightness")


async def _current_effect(facade, virtual_id: str) -> dict | None:
    """Read-only GET of virtual_id's currently-active effect
    ({"config": ..., "name": ..., "type": ...}), or None if unknown (bad id,
    no host, or nothing active yet)."""
    resp = await facade.handle("GET", f"/api/virtuals/{virtual_id}")
    if resp.status_code != 200:
        return None
    return resp.json().get(virtual_id, {}).get("effect") or None


async def _is_type_switch(facade, virtual_id: str, effect_type: str) -> bool:
    """True if virtual_id is NOT currently running effect_type (read-only
    GET, no write-plane effect). Unknown (GET fails — bad id, no host) reads
    as False so the write still goes out as a single PUT and the PUT itself
    reports the real error, unchanged from today."""
    current = await _current_effect(facade, virtual_id)
    current_type = (current or {}).get("type")
    return current_type is not None and current_type != effect_type


def _carry_forward_brightness(config: dict, current_effect: dict | None) -> dict:
    """A genuine effect-type switch builds a FRESH effect instance
    (fx/effects/__init__.py:_apply_config's `self._config != {}` branch) —
    any base CONFIG_SCHEMA field the outgoing write doesn't set falls back
    to LedFX's schema default (1.0), not whatever the room was actually
    showing a moment before. 28 of his 50 real colour sets never author
    `background_brightness` for crystal-mapper, so this was a real, visible
    full-brightness flash on every one of them
    (data/spectra-transition-brightness-flash/report.md). Carry the
    previous effect's value forward instead — no prior effect
    (current_effect is None, e.g. process start before any fire has ever
    touched this virtual) has nothing to carry, so today's implicit default
    is correct there."""
    prev_config = (current_effect or {}).get("config") or {}
    carried = {k: prev_config[k] for k in _CARRY_FORWARD_KEYS
              if k not in config and k in prev_config}
    return {**config, **carried} if carried else config


async def _apply_via_facade(writes: list[dict], transition_ms: int = 0,
                            cut: bool = False,
                            program: Optional[dict] = None) -> None:
    global _type_switches_landed, _last_type_switch, _out_of_scope_skipped
    from fx import facade
    # THE TAKE SCOPE IS A WRITE BOUNDARY (fx/VENDOR.md #42): a scene names
    # every virtual it targets, and during a scoped take most of them were
    # held back. Writing one would activate it (the facade now refuses), so
    # they are SKIPPED here — the in-scope writes still land, and the scene
    # fire is not failed over fixtures this take was never handed.
    skipped = [w["virtual_id"] for w in writes
               if facade.out_of_scope(w["virtual_id"])]
    if skipped:
        _out_of_scope_skipped += len(skipped)
        logger.info("fx seam: skipped %d write(s) outside the take scope: %s",
                    len(skipped), sorted(set(skipped)))
        writes = [w for w in writes if w["virtual_id"] not in skipped]
    writes = _redirect_room_effect(writes)
    for w in writes:
        vid = w["virtual_id"]
        switching = transition_ms > 0 or cut or program is not None
        current = (await _current_effect(facade, vid)
                   if switching else None)
        current_type = (current or {}).get("type")
        if switching and current_type is not None \
                and current_type != w["effect_type"]:
            # fx/facade.py's stale-tween-PUT guard (447-461) silently drops
            # a combined type-switch+transition PUT — a blend only makes
            # sense between two states of the SAME effect. Land the switch
            # instantly first; the write already carries the full target
            # config, so there is nothing left to tween.
            w = {**w, "config": _carry_forward_brightness(w["config"], current)}
            resp = await facade.handle(
                "PUT", f"/api/virtuals/{vid}/effects",
                json=_body(w, 0, cut, program))
            _type_switches_landed += 1
            _last_type_switch = {"virtual_id": vid, "effect_type": w["effect_type"]}
        else:
            resp = await facade.handle(
                "PUT", f"/api/virtuals/{vid}/effects",
                json=_body(w, transition_ms, cut))
        if _refuses_for_no_effect(resp):
            await _seed_effect(w)
            continue
        resp.raise_for_status()
    logger.info("fx seam: %d writes applied in-process (spectra owns)",
                len(writes))
