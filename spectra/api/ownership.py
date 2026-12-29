"""Light ownership + the SPECTRA LIVENESS ENDPOINT (S3).

  GET  /api/ownership          — the durable ownership record, inspectable:
      owner, in-flight handover (step/from/to/age), armed latch, whether the
      live stack is up, history trail.
  POST /api/ownership/handover — the owner's switch: {"to": "spectra" |
      "spot-effects", "quiet": false}. While the record names `engine` it is
      refused (409, naming come-back): the way back from `engine` is
      `POST /api/ownership/come-back` below, which runs this same take with
      the record's current `switch` counter. `quiet: true` (spectra only — see
      `handover.run_handover`'s own `quiet` parameter and `night_take.py`'s
      module docstring for the full mechanism) brings the stack up BLACK
      and never calls `engine.go_live()`, so nothing is animating the room
      afterward; every other gate, failure mode and release semantic is
      identical to an ordinary take. This is the HTTP surface for the same
      quiet take the self-taking night uses — added 2026-09-23
      (`data/kiosk-exposure-lever-no-response/report.md`) so a calibration
      can be run under a genuinely dark, non-animating room without the
      SPECTRA_NIGHT_SELF_TAKE arming lever or the released-room-only
      restriction that lever carries. REFUSED (403) unless the
      SPECTRA_HANDOVER_ARMED latch is set on the process; 409 when the
      record refuses (already
      owner / already in flight / `engine`);
      412 when the to-side's go-day preparation
      is missing (the readiness gate — refused BEFORE quiesce, room
      untouched, the error names the preparation and its command); on a
      step failure returns 502 with the landing — always a settled single
      owner, never split. FROM `released`, "to": "spectra" runs this SAME
      staged, readiness-gated handover — the way back from the panic
      release (spectra/services/handover.py's from_world==RELEASED
      handling); still requires SPECTRA_HANDOVER_ARMED, same as any other
      handover. Since 2026-08-21 (owner ruling: one unreachable device
      must not keep the whole room dark) that way back COMMITS a PARTIAL
      activation instead of aborting to darkness: HTTP 200 with
      result="committed-partial" and an `activation` report naming every
      light it could not bring up and why (spectra/services/
      activation_report.py); the same report rides on GET /ownership as
      `activation` until the stack is torn down, rechecked every 30 s.
      EVERY CALL TO THIS ROUTE NAMES ITS CALLER at WARNING before anything
      is decided — peer address:port, User-Agent, and for a caller on this
      host the pid, cwd and command line of the process that actually
      asked (spectra/services/caller_identity.py). Refusals are named too.
      Observation only: best effort, bounded, and incapable of failing,
      delaying or altering a take.
      "wait": true (default — every caller before this field existed,
      including the Spectra UI's own "Take back" button) blocks until the
      handover settles, exactly as above. "wait": false (found necessary
      2026-10-05: Home Assistant's own rest_command client timeout outran
      a slow activation and reported the call failed even though it landed
      moments later) answers at once — 202 with `{"result": "accepted"}` —
      while the SAME handover keeps running in the background; every
      cheap, inline check (armed, already-owner 409, readiness 412) still
      refuses immediately, only the slow part (pretake ping, quiesce,
      activate, verify, commit) moves to the background, and a poller
      reads GET /ownership (its "handover" block while in flight, then
      "owner"/"activation" once it lands) for the outcome.
      "request_id" (optional; letters, digits, `_` and `-`, at most 64) is
      the caller's own name for this take. It is written into the record's
      `handover_begin` row, so a caller that never got its answer finds its
      own take in `history` and never mistakes somebody else's for it.
  POST /api/ownership/release  — THE PANIC HANDLE (spectra/services/
      release.py): one press, no body, no confirmation — the press is the
      consent. NOT gated by SPECTRA_HANDOVER_ARMED (going to no-writer is
      safe to allow unless `engine` holds the lights), and it needs no
      token. Idempotent — pressing it again while already
      released just repeats the note in history. 409 only if a handover is
      genuinely mid-flight (settle it, or wait for the stale-handover
      recovery, then press again), or while the record names `engine`. A
      press that is not refused always lands `released`;
      cleanup runs against BOTH worlds regardless of which the record said
      owned, announces itself to River the moment the Hue fade has let his
      bulbs go (`release_ping`, additive — see the handler), and a
      post-release verification read-back decides the result:
      200 result="released" when confirmed, 207
      result="released-unverified" with `problems` when a device could not
      be confirmed dark (the caller should treat this as still-lit until
      proven otherwise, not as success).
  POST /api/ownership/recover  — land a crash-orphaned handover (age-gated;
      also runs automatically at engine start).
  POST /api/ownership/stand-down — {"switch": N}: record `engine`, hold the
      last picture and stop the drawing stack (spectra/services/
      stand_down.py). 200 with a report read from real state, 207 when
      something is left open, 409 for an old counter, a handover in flight or
      a stack still coming up, 403 when not armed.
  POST /api/ownership/come-back — {"switch": N, "other_side_stopped": true}:
      the ordinary take, from `engine` at exactly N, and the only way back
      from `engine`. 409 `refused-other-engine-writing` while a Hue area is
      still streaming (only logged with "wait": false). The answer carries
      `strips` (`live`, `lm`, `lip`, `fps` per configured WLED, read just
      before the take) and `strip_warning`, naming any strip that still
      looks written; a strip never refuses.
      Both need `Authorization: Bearer <SPECTRA_SWITCH_TOKEN>`, checked
      before every other answer: 401 without it, and for every call while
      the variable is unset.

  GET  /api/liveness — THE BINDING CONTRACT (data/spectra-design-decisions
      .md): a stable address whose handler traverses the real render/write
      path, reporting PER-VIRTUAL FRAME-FLUSH FRESHNESS (stamps fed by the
      render loop's own VirtualUpdateEvent, fired after assemble+flush).
      Since 2026-12-25 it also carries `render_stall` +
      `never_stamped_grace_s` (both additive, both informational): the
      systemd dead-man's OWN named view of which ACTIVE virtuals are
      stale, how old each stamp is, and WHY. See `live_host.
      liveness_stall_virtual_ids()` for the one-directional invariant
      between the two predicates — this endpoint may be STRICTER than
      the dead-man, never laxer.
      Stable address, shared process today and standalone after the split:
          /spectra/api/liveness
      (spectra/app.py mounts this router under /spectra in main.py; the
      standalone entry serves the identical URL space, so the fleet's
      external checker survives the switchover with at most a host:port
      change.) HTTP 200 when healthy, 503 when not:
        owner=spectra      healthy iff the live stack is up, every ACTIVE
                           virtual flushed within stale_after_s, AND every
                           config-declared virtual actually came up
                           (activation_gaps == {} — the crystal lazy-
                           activation class, report gate e3, 2026-08-14:
                           a virtual absent from "every ACTIVE virtual"
                           above is invisible to that check alone, which
                           is exactly how a partial activation used to
                           report healthy). activation_gaps is additive to
                           the v1 contract — {} on every prior-shape
                           response, non-empty only on this new failure
                           class; existing consumers reading known keys are
                           unaffected. write_seam (added 2026-08-14,
                           spectra-room-fault-diagnosis) is likewise
                           additive and informational-only, never affecting
                           `healthy`: fx_seam.stats()'s count of requested
                           effect-type switches the write seam had to land
                           as an instant PUT to avoid fx/facade.py's
                           stale-tween-PUT drop (frame freshness alone
                           can't tell a virtual streaming the WRONG effect
                           apart from a healthy one). param_watchdog
                           (added 2026-08-21) is additive and informational
                           the same way: the param orphan watchdog's
                           restore count/suspicions/give-ups
                           (spectra/services/param_watchdog.py), so a
                           recurring orphan is visible on the fleet's own
                           check rather than merely handled. activation
                           (added 2026-08-21) is additive and informational
                           the same way: the activation report (spectra/
                           services/activation_report.py) — which lights
                           the last take-back/resume had to skip, why, and
                           whether they have since come back. NEVER part
                           of `healthy`: a device-level skip must not
                           restart-loop the service through the systemd
                           dead-man.
        owner=spot-effects healthy iff SPECTRA is correctly DARK (a live
                           stack without ownership is the split-brain
                           tripwire → 503).
        owner=released     healthy-DARK iff the SPECTRA live stack is down
                           (the panic release's job) — a deliberately
                           released room reports state "released", healthy
                           200, same as any other correctly-dark state; a
                           live stack while released is the same split-brain
                           tripwire as above → 503.
        handing-over       503, state "switching" — truthful during the
                           brief window the room changes hands.
      Never delete or repoint without the Admiral's word.
"""
from __future__ import annotations

import asyncio
import hmac
import json
import logging
import time
from typing import Annotated, Optional

from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from spectra.engine_port import light_engine
from spectra.engine_port import messages as port_messages
from spectra import config
from spectra.services import activation_report, pretake_ping
from spectra.services import caller_identity
from spectra.services import dark_fixture_watch
from spectra.services import flare_preview_hold
from spectra.services import frame_watchdog
from spectra.services import fx_seam
from spectra.services import handover as handover_svc
from spectra.services import ownership_reconciler
from spectra.services import param_watchdog
from spectra.services import live_host
from spectra.services import stand_down as stand_down_svc
from spectra.services.live_host import NEVER_STAMPED_GRACE_S, STALE_AFTER_S

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api", tags=["spectra-ownership"])

LIVENESS_CONTRACT = "spectra-liveness-v1"
LIVENESS_ADDRESS = "/spectra/api/liveness"

#: `POST /ownership/handover {"wait": false}`'s background tasks, referenced
#: so the loop cannot drop one half-run (the same pattern handover.py's own
#: `_BACKGROUND` uses for its after-take tasks).
_BACKGROUND_HANDOVERS: set = set()


class HandoverRequest(BaseModel):
    to: str
    #: A SCOPED TAKE — bring up only the fixtures behind these carriers, or
    #: behind the carriers of this room. Omitted (the default, and the
    #: room-ownership bar's own press) is the whole room, byte-identical to
    #: before this field existed: "give SPECTRA the room" is a whole-room
    #: act and stays one. It exists for the OTHER kind of take — a capture
    #: run driven by hand, which has no business bringing up the Hue
    #: entertainment groups spanning the rest of his house. See
    #: spectra/services/take_scope.py, and note it is IGNORED for a handover
    #: to spot-effects, which has no scope concept.
    room_id: Optional[str] = None
    carrier_ids: Optional[list[str]] = None
    #: THE QUIET TAKE, exposed on the button — 2026-09-23,
    #: `data/kiosk-exposure-lever-no-response/report.md`. `False` (the
    #: default, and every caller before this field existed) is an ordinary
    #: take: the stack restores each virtual's stored effect and the engine
    #: goes live. `True` — spectra only, per `handover.run_handover`'s own
    #: `quiet` parameter — brings the stack up BLACK and never calls
    #: `engine.go_live()`, so a calibration run underneath it is never
    #: corrupted by the show animating mid-capture. IGNORED for a handover
    #: to spot-effects, which owns no such mode.
    quiet: bool = False
    #: Found 2026-10-05 (the first real Home Assistant take-back): her
    #: rest_command's own client timeout outran a slow activation (two
    #: unreachable sconces each retried before the take committed partial,
    #: ~50 s total) and she reported the call failed even though it landed
    #: moments later — a settled single owner neither side could see.
    #: `True` (default — every caller before this field existed, including
    #: the Spectra UI's own "Take back" button) is the exact OLD shape:
    #: this call blocks until the handover settles and returns its full
    #: result. `False` starts the SAME handover in the background and
    #: answers at once (202) with nothing settled yet — the caller polls
    #: `GET /ownership` (its `handover` block while in flight, then
    #: `owner`/`activation` once it lands) for the outcome, the
    #: `/house/recheck` pattern applied here. Never changes ownership
    #: semantics — `run_handover` itself is untouched either way.
    wait: bool = True
    #: The ownership record's counter. Only come-back's own take carries it:
    #: while the record names `engine` this route refuses every take.
    switch: Optional[int] = None
    #: The caller's own name for this request. It lands on the record's
    #: `handover_begin` row, which is how a caller whose answer was lost
    #: tells its own take from somebody else's.
    request_id: Optional[str] = Field(
        None, pattern=r"^[A-Za-z0-9_-]{1,64}$")


def _record_json() -> dict:
    record = light_engine().ownership_record()
    out = {
        "owner": record["owner"],
        # What a way back from `engine` must carry. The record omits the key
        # until the engine first changes.
        "switch": record.get("switch", 0),
        "handover": record["handover"],
        "updated_at": record["updated_at"],
        "armed": config.handover_armed(),
        "live_stack_active": live_host.live.active,
        "history": record["history"],
        # The activation report (spectra/services/activation_report.py):
        # None unless the live stack is up and an activation was recorded;
        # `partial` + `skipped[]` name every light the last take-back/
        # resume could not bring up, and whether it has since recovered.
        "activation": activation_report.status(),
        # THE DARK FIXTURE WATCH (spectra/services/dark_fixture_watch.py):
        # a light SPECTRA is streaming to RIGHT NOW that is not lit — off
        # at its own firmware, at zero brightness, refusing our stream, or
        # gone from the network. The activation report above is a snapshot
        # of one activation and by construction can never notice a fixture
        # that was fine and then went (his 2026-08-15 and 2026-09-06
        # tv-backlight reports); this is the continuous half, on its own
        # cadence, and the room bar renders both.
        "dark_fixtures": dark_fixture_watch.status(),
        # THE SECOND-WRITER WARNING (spectra/services/ownership_reconciler.py,
        # repaired HOUS-372-18): one of SPECTRA's own WLEDs reporting that
        # realtime data is arriving from an address that is NOT this host,
        # while this record says SPECTRA owns the room. It warns and NEVER
        # changes a light — no release, no write, no restart (the Admiral,
        # HOUS-372-18: "Repair it: it warns, and never changes a light"). A
        # lent or voice-borrowed fixture is skipped, and a second program on
        # SPECTRA's OWN computer is still missed, because it shares this
        # host's address — see that module's docstring.
        "second_writers": ownership_reconciler.status(),
        # A Hue area whose entertainment session is NOT started because it
        # holds a bulb Spectra may not light (fx/hue_scope.py — a generic
        # safety net; empty in the ordinary case, since every bulb in his
        # Music Group area is allow-listed): {device_id: the sentence}.
        "hue_stream_refusals": live_host.live.hue_stream_refusals(),
    }
    if record["handover"]:
        out["handover"]["age_s"] = round(
            time.time() - record["handover"]["started_at"], 1)
    return out


@router.get("/ownership")
async def get_ownership():
    return _record_json()


def _pretake_json(to_world: str) -> Optional[dict]:
    """THE PRE-TAKE PING'S OUTCOME, for the take this route just performed.

    `run_handover` returns an `OwnershipRecord` and has nowhere to hand this
    back, so it is read from the module's remembered result the way a
    partial activation is read from `activation_report.current()` — with the
    same care that makes that pattern safe: `last()` describes the LAST
    announcement, so it is reported ONLY for a take in the direction that
    actually announces one. A give-back never pings, and must never wear a
    previous take's status.

    A `failed` ping is a committed handover with a VISIBLE note attached —
    never a refusal. Nothing about the room changes on it."""
    if to_world != port_messages.OWNER_SPECTRA:
        return None
    result = pretake_ping.last()
    return None if result is None else result.as_dict()


def _requested_scope(body: HandoverRequest):
    """`take_scope.ScopeOutcome` when this request asked to be narrowed, or
    None when it did not (the whole room, unchanged).

    Only ever consulted for a take TO SPECTRA: spot-effects runs its own
    world and there is nothing here that could narrow it."""
    if body.to != port_messages.OWNER_SPECTRA:
        return None
    if not body.room_id and not body.carrier_ids:
        return None
    from spectra.services import take_scope
    if body.carrier_ids and not body.room_id:
        virtuals = take_scope.load_config_virtuals()
        narrowed = take_scope.scope_for_carriers(body.carrier_ids, virtuals)
        if narrowed is None:
            return take_scope.ScopeOutcome(
                None, f"the carriers {list(body.carrier_ids)} could not be "
                      f"placed in the fx-live config")
        return take_scope.ScopeOutcome(
            narrowed,
            f"scoped to {len(narrowed.device_ids)} device(s) behind "
            f"{len(narrowed.carriers)} carrier(s)")

    class _Item:
        room_id = body.room_id
        carrier_ids = body.carrier_ids
        emitter_ids = None

    return take_scope.resolve_for_items([_Item()])


async def _name_the_caller(request: Optional[Request], to_world: str) -> None:
    """WHO ASKED FOR THE ROOM — logged before anything is decided.

    Two unannounced takes in two days (2026-09-09 18:10:31, 2026-09-10
    19:59:45) could only have their origin INFERRED, because nothing on this
    route recorded who called it. This is that record, and it runs FIRST —
    ahead of the `to` validation and the armed gate — so a REFUSED take is
    named too. An attempt nobody owns up to is exactly as worth knowing about
    as one that landed.

    OBSERVATION ONLY, AND NEVER IN THE WAY: `describe_request` does not
    raise, runs its /proc work on a worker thread, and is bounded by
    `caller_identity.AWAIT_BUDGET_S`; the `except` below is the last
    backstop. Nothing here can fail, hang or alter a handover — see
    spectra/services/caller_identity.py, which also carries WHY the lookup
    resolves the CLIENT end of the socket rather than this server's."""
    try:
        if request is None:
            logger.warning("handover: REQUESTED to=%s by an IN-PROCESS "
                           "caller (no HTTP request, so no peer to name)",
                           to_world)
            return
        caller = await caller_identity.describe_request(request)
        logger.warning("handover: REQUESTED to=%s by %s", to_world,
                       caller.line())
    except Exception:                                   # pragma: no cover
        logger.exception("handover: could not name the caller (the take "
                         "itself is unaffected)")


async def _run_handover_background(to_world: str, take) -> None:
    """The `wait: false` half of `POST /ownership/handover`: the caller
    already got its 202, so every outcome here can only be LOGGED, never
    returned — `GET /ownership` is where a poller finds out what actually
    happened. `run_handover` itself already lands a settled single owner
    on every path it defines (committed, committed-partial, or a
    `HandoverFailed` it commits around before raising) — these except
    clauses exist only so a genuinely unexpected exception is seen and
    named instead of vanishing into an unawaited task."""
    try:
        await take.run()
    except port_messages.OwnershipRefused as exc:
        logger.warning("handover (background): %s refused — %s",
                       to_world, exc)
    except handover_svc.HandoverRefused as exc:
        logger.warning("handover (background): %s refused — %s",
                       to_world, exc)
    except handover_svc.HandoverFailed as exc:
        logger.error("handover (background): %s failed — %s", to_world, exc)
    except Exception:                                   # noqa: BLE001
        logger.exception("handover (background): %s crashed", to_world)


@router.post("/ownership/handover")
async def post_handover(body: HandoverRequest, request: Request = None):
    # `request` defaults so the route stays callable as a plain coroutine —
    # several existing tests drive it that way, and an in-process call has no
    # peer to name, which `_name_the_caller` reports as exactly that. FastAPI
    # special-cases the `Request` annotation, so a real HTTP call still gets
    # the real request regardless of the default.
    return await _handover(body, request)


async def _handover(body: HandoverRequest, request: Optional[Request], *,
                    from_come_back: bool = False):
    # `from_come_back` is a parameter of this function and not of the route:
    # FastAPI would read a route parameter from the query string, and then
    # any caller could claim it.
    if not from_come_back:
        # Come-back named its caller before its token check.
        await _name_the_caller(request, body.to)
    targets = light_engine().take_targets()
    if body.to not in targets:
        raise HTTPException(422, f"to must be one of {targets}")
    if not config.handover_armed():
        raise HTTPException(
            403, "handover not armed — the room changes hands only on the "
            "owner's word (export SPECTRA_HANDOVER_ARMED=1; see "
            "docs/SPECTRA_HANDOVER.md)")
    if not from_come_back and light_engine().owner() == port_messages.OWNER_ENGINE:
        # The counter is published on GET /ownership, so it proves only that
        # an order is current. Come-back also carries the switch's word that
        # the other engine stopped, which is the only proof for the strips.
        raise HTTPException(
            409, "the record names engine: the way back is "
            "POST /api/ownership/come-back, not this route")
    scope = _requested_scope(body)
    if scope is not None and scope.scope is None:
        # A SCOPE THAT COULD NOT BE PLACED IS A REFUSAL, NOT A WIDENING.
        # An unattended night widens (a missed narrowing costs a wasted
        # night, and the alternative is a room that comes up missing the
        # fixture the run needed) — but somebody who ASKED for a narrow take
        # and silently got the whole house is the incident this whole change
        # is about. Nothing has moved: this is before the record does.
        return JSONResponse(
            {"result": "refused-scope-unresolved", "error": scope.reason,
             "record": _record_json()}, status_code=422)
    # QUIET IS SPECTRA-ONLY — spot-effects owns no such mode, and passing
    # it there would be a silent no-op wearing a name that implies it did
    # something (see the field's own docstring).
    quiet = bool(body.quiet) and body.to == port_messages.OWNER_SPECTRA
    wanted = port_messages.Take(
        groups=(port_messages.plain_copy(sorted(scope.scope.virtual_ids))
                if scope is not None else None),
        quiet=quiet, to_owner=body.to, switch=body.switch,
        request_id=body.request_id)
    if not body.wait:
        # THE 500 THIS EXISTS FOR: a slow activation (two unreachable
        # sconces' own retries, ~50 s in the field) outran Home Assistant's
        # rest_command client timeout — the handover still landed moments
        # later, with nothing on either side left to show it. Every CHEAP,
        # inline check still runs inline (already-owner, readiness) so a
        # call that was never going to do anything still gets an
        # immediate, honest refusal; only the slow part — pretake ping,
        # quiesce, activate, verify, commit — moves to the background.
        take = light_engine().prepare_take(wanted)
        in_the_way = light_engine().begin_refusal(body.to, body.switch)
        if in_the_way is not None:
            raise HTTPException(409, in_the_way)
        refusal = await take.refusal()
        if refusal is not None:
            return JSONResponse(
                {"result": "refused-preparation-missing", "error": refusal,
                 "record": _record_json()}, status_code=412)
        task = asyncio.get_running_loop().create_task(
            _run_handover_background(body.to, take),
            name=f"handover-background-{body.to}")
        _BACKGROUND_HANDOVERS.add(task)
        task.add_done_callback(_BACKGROUND_HANDOVERS.discard)
        return JSONResponse(
            {"result": "accepted", "to": body.to,
             "note": "the handover is running in the background — poll "
                     "GET /ownership for its outcome (the \"handover\" "
                     "block while in flight, then \"owner\"/\"activation\")",
             "poll": "/api/ownership", "record": _record_json()},
            status_code=202)
    try:
        ownership = await light_engine().prepare_take(wanted).run()
    except port_messages.OwnershipRefused as exc:
        raise HTTPException(409, str(exc))
    except handover_svc.OtherEngineWriting as exc:
        return JSONResponse(
            {"result": "refused-other-engine-writing", "error": str(exc),
             "record": _record_json()}, status_code=409)
    except handover_svc.HandoverRefused as exc:
        return JSONResponse(
            {"result": "refused-preparation-missing", "error": str(exc),
             "record": _record_json()}, status_code=412)
    except handover_svc.HandoverFailed as exc:
        # A FAILED TAKE STILL ANNOUNCED ITSELF. The ping fires ahead of
        # quiesce, so River was told and may be holding a snapshot of a room
        # that never changed hands — she restores it either way, and saying
        # so here is what stops that from being a silent loose end. The two
        # refusal paths above are BEFORE the ping and carry nothing.
        failed = {"result": "failed-landed-single-owner", "error": str(exc),
                  "record": _record_json()}
        ping = _pretake_json(body.to)
        if ping is not None:
            failed["pretake"] = ping
        return JSONResponse(failed, status_code=502)
    report = activation_report.current()
    out = {"result": "committed", "owner": ownership.owner,
           "record": _record_json()}
    if report is not None and report.partial \
            and report.source == activation_report.SOURCE_TAKE_BACK:
        # Committed, but not over every light — say so in the response
        # itself (the bar's toast), not only in the record/log.
        out["result"] = "committed-partial"
        out["activation"] = report.to_json()
    ping = _pretake_json(body.to)
    if ping is not None:
        out["pretake"] = ping
    if scope is not None:
        # WHICH OF HIS FIXTURES THIS TAKE ACTUALLY BROUGHT UP, in the
        # response that performed it — a narrowed take must never be
        # something he has to infer from what his house looks like.
        out["scope"] = scope.as_dict()
    return out


def _authorise_switch(authorization: Optional[str], route: str) -> None:
    """The switch's bearer token, by the night-run routes' rule
    (spectra/api/night_run.py): read fresh, compared in constant time, and
    401 alike for an absent, malformed or mismatched token, and for every
    call while none is set."""
    expected = config.switch_token()
    presented = ""
    if authorization and authorization.lower().startswith("bearer "):
        presented = authorization[7:].strip()
    # Compared as bytes: `hmac.compare_digest` raises on a str holding a
    # character outside ASCII, which would answer 500 instead of 401.
    if not expected or not presented or not hmac.compare_digest(
            presented.encode(), expected.encode()):
        # Never log the presented value.
        logger.warning("%s: refused a call without the switch's token", route)
        raise HTTPException(401, f"{route} needs the switch's bearer token")


class StandDownRequest(BaseModel):
    switch: int


class ComeBackRequest(BaseModel):
    switch: int
    #: The switch's word that the other engine has stopped writing. For strips
    #: it is the only proof: come-back reads them and reports, and the take
    #: also asks the Hue bridges.
    other_side_stopped: bool = False
    wait: bool = True


# `authorization` defaults to None rather than `Header(default=None)` so that
# a direct call without it reads as no token, not as a truthy FieldInfo.
@router.post("/ownership/stand-down")
async def post_stand_down(
        body: StandDownRequest, request: Request = None,
        authorization: Annotated[Optional[str], Header()] = None):
    """Give the lights to the other engine (spectra/services/stand_down.py).
    200 with `ok` true when the report finds everything closed; 207 when it
    does not, with the record naming `engine` either way. 401 without the
    switch's token. Armed-gated like a take: without the latch there would
    be no way back."""
    await _name_the_caller(request, port_messages.OWNER_ENGINE)
    _authorise_switch(authorization, "stand-down")
    if not config.handover_armed():
        raise HTTPException(
            403, "handover not armed — Disco Lights could not take the "
            "lights back (export SPECTRA_HANDOVER_ARMED=1)")
    try:
        report = await stand_down_svc.stand_down(body.switch)
    except port_messages.OwnershipRefused as exc:
        raise HTTPException(409, str(exc))
    record = light_engine().ownership_record()
    return JSONResponse(
        {"result": "stood-down" if report["ok"] else "stood-down-unverified",
         "owner": record["owner"], "switch": record.get("switch", 0),
         "report": report},
        status_code=200 if report["ok"] else 207)


@router.post("/ownership/come-back")
async def post_come_back(
        body: ComeBackRequest, request: Request = None,
        authorization: Annotated[Optional[str], Header()] = None):
    """The way back from `engine`: the ordinary take, once the switch says
    the other side has stopped. 401 without the switch's token. The take
    itself refuses any counter but the record's current one. Every answer
    the take gives carries `strips` and `strip_warning`, read just before
    it (stand_down.strips_before_come_back), its refusals included; a
    refusal before the read has no readings to carry."""
    await _name_the_caller(request, port_messages.OWNER_SPECTRA)
    _authorise_switch(authorization, "come-back")
    if not body.other_side_stopped:
        raise HTTPException(
            409, "come-back needs the other engine to have stopped "
            "(other_side_stopped)")
    record = light_engine().ownership_record()
    if record["owner"] != port_messages.OWNER_ENGINE:
        raise HTTPException(
            409, f"nothing to come back from: the owner is {record['owner']}")
    strips = await stand_down_svc.strips_before_come_back()
    try:
        answer = await _handover(
            HandoverRequest(to=port_messages.OWNER_SPECTRA,
                            switch=body.switch, wait=body.wait),
            request, from_come_back=True)
    except HTTPException as refusal:
        # `detail` stays where FastAPI puts it, so a caller reading the
        # refusal reads it as before.
        return JSONResponse({"detail": refusal.detail, **strips},
                            status_code=refusal.status_code,
                            headers=refusal.headers)
    if isinstance(answer, JSONResponse):
        return JSONResponse({**json.loads(bytes(answer.body)), **strips},
                            status_code=answer.status_code)
    return {**answer, **strips}


@router.post("/ownership/release")
async def post_release():
    """THE PANIC HANDLE. No body, no confirmation, not armed-gated — the
    press is the consent. 409 if a handover is genuinely mid-flight, or
    while the record names `engine`. Otherwise the record lands `released`;
    when post-release verification
    can't confirm reality matches (a device still lit), this reports
    result="released-unverified" with the specific `problems` instead of a
    clean "released", at HTTP 207 — loud, not silent, per the merge-scout
    two-writers report (2026-08-13).

    `release_ping` carries whether River was told the room is hers again
    (`pretake_ping.after_release`, fired right after the Hue fade). It is
    ADDITIVE: a ping that did not land never makes a genuinely dark room
    report `released-unverified`, because whether the room let go and
    whether her restore watch heard about it are two different facts. Empty
    means nothing was announced — the already-released no-op press."""
    try:
        result = await light_engine().apply(
            port_messages.Release("owner panic release (API)"))
    except port_messages.OwnershipRefused as exc:
        raise HTTPException(409, str(exc))
    if not result.verified:
        return JSONResponse(
            {"result": "released-unverified", "owner": result.ownership.owner,
             "problems": list(result.problems), "record": _record_json(),
             "release_ping": result.release_ping},
            status_code=207)
    return {"result": "released", "owner": result.ownership.owner,
            "record": _record_json(), "release_ping": result.release_ping}


@router.post("/ownership/recover")
async def post_recover():
    landed = light_engine().apply_now(port_messages.RecoverHandover())
    return {"recovered": landed, "record": _record_json()}


@router.get("/liveness")
async def get_liveness():
    engine = light_engine()
    owner = engine.owner()
    freshness = await engine.get_freshness(port_messages.GetFreshness())
    virtuals = freshness.groups
    # `is_online` is a METHOD on fx.devices.Device, not a property —
    # `bool(d.is_online)` was `bool(<bound method>)`, i.e. hardcoded
    # True for every device on every response, forever. Called now, so
    # the field at least reports the flag it claims to. THE HONEST
    # LIMIT, and it is why dark_fixtures below had to exist: even
    # called, `_online` is set True when the driver is built and is
    # only ever cleared by an OSError out of `sendto`, which a UDP
    # unicast to a dead host does not raise on Linux — so this is not
    # a reachability signal for a WLED and must never be read as one.
    devices = engine.running_lights() or {}

    activation_gaps = live_host.live.activation_gaps() if freshness.live else {}
    # THE DEAD-MAN'S OWN VIEW (2026-12-25 watchdog kill, report §8 items 1-2).
    # `render_stall` is the SAME computation the systemd dead-man withholds
    # pings over (`live_host.render_stall()`), named: which ACTIVE virtuals
    # are stale, how old each stamp is, whether it ever stamped at all, and
    # WHY — read off the live virtual. Before this, the one surface that
    # could have diagnosed the fault live showed a bare `fresh: false` per
    # virtual and the trip log named nothing at all.
    render_stall = freshness.stall if freshness.live else None
    mapping_hold = None
    if freshness.live and owner == port_messages.OWNER_SPECTRA:
        mapping_hold = frame_watchdog.mapping_hold(
            {vid for vid, v in virtuals.items() if v["active"] and v["fresh"]},
            flare_preview_hold.seconds_since_held())
    if mapping_hold is not None:
        # Only "switched off by the capture" is excused: a carrier that is
        # gone from the host, or up but not flushing, is still a gap.
        activation_gaps = {
            vid: why for vid, why in activation_gaps.items()
            if not (vid in mapping_hold["off_air"] and vid in virtuals
                    and not virtuals[vid]["active"])}
    if owner == port_messages.OWNER_SPECTRA:
        state = "live" if freshness.live else "dark"
        # The crystal lazy-activation class (report gate e3, folded in as
        # first-class alongside the reconciler, 2026-08-13): a config-
        # declared virtual that never came up is a loud failure here too,
        # continuously — not just at the one-shot handover verification
        # that first reported success on it.
        # ONE FRESHNESS PREDICATE, shared with the systemd dead-man
        # (2026-12-25, report §8 item 2): `render_stall is None` IS
        # `live.fresh()`, so this endpoint and `frame_watchdog` can never
        # give two different answers about the same room. The per-virtual
        # `fresh` flags above stay STRICT and ungraced — they are the raw
        # facts, and `virtuals[].never_stamped` + `render_stall.warming`
        # are what say "up but not drawing YET". `activation_gaps` is the
        # additional, stricter condition the dead-man deliberately does not
        # share (see live_host.activation_gaps' own docstring): a
        # config-declared virtual that never came up is reported here and
        # must never restart-loop the service.
        healthy = freshness.live and not activation_gaps and render_stall is None
    elif owner == port_messages.OWNER_HANDING_OVER:
        state = "switching"
        healthy = False
    elif owner == port_messages.OWNER_RELEASED:
        state = "split-brain" if freshness.live else "released"
        healthy = not freshness.live
    else:
        state = "split-brain" if freshness.live else "dark"
        healthy = not freshness.live

    return JSONResponse(
        {
            "contract": LIVENESS_CONTRACT,
            "address": LIVENESS_ADDRESS,
            "owner": owner,
            "state": state,
            "healthy": healthy,
            "stale_after_s": STALE_AFTER_S,
            # Additive (2026-12-25): the bounded window a virtual that has
            # NEVER stamped since the stack came up gets before it counts
            # against the systemd dead-man. `virtuals[].fresh` and the
            # `healthy` bit below keep NO grace — this endpoint is allowed
            # to be stricter than the dead-man, never laxer.
            "never_stamped_grace_s": NEVER_STAMPED_GRACE_S,
            "virtuals": virtuals,
            "devices": devices,
            "activation_gaps": activation_gaps,
            # Additive (2026-12-25, the render-plane dead-man): null while
            # the render plane is healthy (and while the stack is down);
            # otherwise the named stall the dead-man is acting on. NEVER
            # relaxes `healthy` — it can only ever be non-null over a state
            # the freshness term above already reports as unhealthy, which
            # is the one-directional invariant
            # `live_host.liveness_stall_virtual_ids()` pins.
            "render_stall": render_stall,
            # Additive: null, or the healthy mapping hold in force — the
            # virtuals a capture brought up (`stand_ins`) and the carriers
            # that took off the air (`off_air`), which are left out of
            # activation_gaps above (spectra/services/frame_watchdog.py).
            # Both lists are empty when a run holds the room and switched
            # nothing, so non-null alone does not mean a carrier is off.
            "mapping_hold": mapping_hold,
            # Additive (spectra-room-fault-diagnosis, 2026-08-14): frame
            # freshness alone can't distinguish "streaming the right effect"
            # from "streaming a stale one" — see fx_seam.stats()'s own
            # docstring. Informational only; never affects `healthy`.
            "write_seam": fx_seam.stats(),
            # Additive (2026-08-21, the param orphan watchdog —
            # spectra/services/param_watchdog.py): how many effect params
            # it has found orphaned away from baseline and restored, what
            # it currently suspects, what it gave up on. A RECURRING
            # orphan is something to SEE here, not something a restart
            # fixes — informational only, never affects `healthy`.
            "param_watchdog": param_watchdog.liveness_summary(),
            # Additive (2026-08-21, the activation report — spectra/
            # services/activation_report.py): which lights the last
            # take-back/resume had to skip, why, and whether they have come
            # back since. Informational only; never affects `healthy`.
            "activation": activation_report.liveness_summary(),
            # Additive (2026-09-06, the dark fixture watch — spectra/
            # services/dark_fixture_watch.py): a fixture SPECTRA is
            # STREAMING TO right now that is reading back dark or gone.
            # Every other signal on this payload said healthy over exactly
            # that state — `virtuals` proves OUR render loop pushed a
            # frame, `devices[].online` is a flag a dead UDP fixture never
            # clears, and `activation_gaps`/`activation` only ever speak
            # about the last activation. Informational only; NEVER part of
            # `healthy`, because the systemd dead-man and the fleet checker
            # read that and a restart cannot fix a switched-off light while
            # it certainly would darken the ones that work.
            "dark_fixtures": dark_fixture_watch.liveness_summary(),
            # Additive (2026-12-26, HOUS-372-18 — the repaired ownership
            # reconciler, spectra/services/ownership_reconciler.py): one of
            # SPECTRA's own WLEDs reporting realtime data from an address
            # that is not this host's, while the record says SPECTRA owns.
            # Informational only; NEVER part of `healthy` — the systemd
            # dead-man and the fleet checker read that, and restarting
            # SPECTRA cannot evict another machine's writer while it
            # certainly would re-activate (and visibly change) his room.
            "second_writers": ownership_reconciler.liveness_summary(),
            # Additive (2026-10-06): a Hue area NOT streamed because it
            # holds a bulb off the allow-list — starting its session would
            # switch that bulb on (fx/devices/hue.py, deviation #52).
            # Informational only; never part of `healthy`.
            "hue_stream_refusals": live_host.live.hue_stream_refusals(),
        },
        status_code=200 if healthy else 503,
    )
