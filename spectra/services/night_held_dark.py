"""THE QUIET REDARKEN — a night starting on a room SPECTRA ALREADY HOLDS,
with the show engine live, puts the show on paper for the capture and hands
it back to the house's current mode at the end. NEVER a take.

────────────────────────────────────────────────────────────────────────────
THE DEFECT THIS FIXES (HOUS-319-1, DJ's HOUS-293-7, 2026-12-23)
────────────────────────────────────────────────────────────────────────────

`evaluate_start()` sets `take_required` only for a RELEASED room with the
self-take lever armed (`night_take.py`). A room SPECTRA already holds the
ordinary way — through a handover, the executor live, a house mode
driving — passes the ownership gate every night and then refuses at
`calibration_runs.py`'s own `_engine_live()` gate: the executor is not the
recording one, so `run_calibration`/`run_amendment` refuse with
`calibration_engine_live()`, every single night, regardless of music. The
night is declared, the window opens, the room is never dark, and the
capture never runs. `night_take.give_back()` is no help here either: it
calls `release_room()`, which is the wrong direction entirely for a room
that was never released.

────────────────────────────────────────────────────────────────────────────
WHY THIS IS NOT A TAKE, AND WHY THAT MATTERS (House's item 5)
────────────────────────────────────────────────────────────────────────────

`night_take.py`'s self-take moves the OWNERSHIP RECORD: a released room
becomes SPECTRA's, under one named lever
(`SPECTRA_NIGHT_SELF_TAKE`), and is released again on every way out. This
module touches NEITHER. The ownership record reads SPECTRA before, during
and after every redarken this module performs — `fx.light_ownership` is
never imported for a write here, only (indirectly, through
`handover.resume_own_room()`) for a read. SPECTRA already owns the room;
what changes is only whether the ENGINE is animating it or writing to
paper, exactly the distinction `engine.go_live()`/`engine.go_dark()` were
built to hold. `SPECTRA_NIGHT_SELF_TAKE` and `SPECTRA_HANDOVER_ARMED` keep
their existing meaning and are read nowhere in this file; his take-back
button (`POST /ownership/handover`) is untouched by any of this and keeps
working, during and after a redarkened night, because the record never
moved for it to fight over.

There is deliberately no arming lever of this module's own. Unlike the
self-take — which hands a sleeping house a capability (taking his room)
it never had before — this is a bug fix to a capability the night already
had every right to use (his room, already SPECTRA's, already supposed to
be measurable overnight) and could not reach because of a gate that did
not know the difference between "a live show is painting this room" and
"a live show is painting this room BECAUSE a night just woke it up".

────────────────────────────────────────────────────────────────────────────
HOW IT DARKENS, AND WHY THIS IS THE SAME LIGHT GUARANTEE THE SELF-TAKE GIVES
────────────────────────────────────────────────────────────────────────────

Two calls, both already proven by `tests/test_quiet_take_dark.py` on the
exact path they share with `night_take.take_room`'s own quiet take:

  1. `handover.SpectraSide().deactivate()` — `engine.go_dark()` (the engine
     stops writing anything decided to a real executor) then
     `live.deactivate()` (the render stack comes down; nothing further is
     streamed to a device from this process).
  2. `handover.SpectraSide(quiet=True).activate()` — a FRESH load of the
     same fx-live config, `FxHost.start(blackout=True)`: every virtual that
     would have restored its stored effect gets `singleColor` #000000 at
     brightness 0 instead (fx/VENDOR.md deviation #32). THE FIRST FRAME
     THIS STACK EVER FLUSHES IS ZEROS — never a fade, never a flash, never
     the stored effect on the way. `engine.go_live()` is never called, so
     the drift conductor, the response engine and the trigger engine keep
     writing to the `RecordingExecutor` — the show runs on paper, and
     `fx_seam` (routing on the ownership record + `facade.set_host`, never
     on the engine's executor) still lands every one of the night's own
     capture writes.

No house scene is fired and no house light is touched, for the same reason
`night_take.py`'s own section on this gives: he is already asleep in a
dark house, and nothing here assumes or changes that.

────────────────────────────────────────────────────────────────────────────
HOW IT RESTORES (House's item 3 — not released, driving the CURRENT mode)
────────────────────────────────────────────────────────────────────────────

`handover.SpectraSide().deactivate()` tears the quiet stack down, then
`handover.resume_own_room()` — the SAME function the ordinary cold start
calls when the record already says SPECTRA owns — reactivates the stack
non-quiet. It mints its grant outright (no record transition: she already
owns) and brings each virtual up from the STORED config, which is the
house layer's own live write surface (`spectra/services/house.py`'s
background tick keeps every mode-driven virtual's stored effect current as
Home Assistant moves between modes). So a night that darkened at "Bedtime"
and ends after Home Assistant has moved the house to another mode comes
back driving THAT mode, not a frozen copy of the one it started under —
exactly what a plain restart of `resume_own_room()` would give, because
that is what this is.

────────────────────────────────────────────────────────────────────────────
THE SNAPSHOT AND CRASH RECOVERY (House's item 6)
────────────────────────────────────────────────────────────────────────────

`NIGHT_REDARKEN_FILE` is written, atomically, BEFORE the engine goes dark —
`night_take.py`'s own reasoning: a crash between this write and the
darkening is still recoverable, and its PRESENCE at a cold start is durable
proof a held room was mid-redarken when this process died, which an
in-memory flag could never survive to say.

RECOVERY IS MOSTLY FREE, because ownership was never touched. At cold
start there is no live stack left over from the crashed process to tear
down — the crash already took it — and `fx/light_ownership`'s own record
still reads SPECTRA, exactly as it did before the crash. So
`app.py`'s existing lifespan order (this module's own
`recover_orphaned_redarken()`, called from `night_run.recover_orphaned_night()`,
BEFORE `handover.resume_own_room()`) only has bookkeeping left to do: clear
the snapshot and stamp the orphaned night's record FAILED-BY-CRASH so it is
not left reading `running` forever. The room itself is given back to the
house's current mode by the cold start's own, ALREADY-EXISTING, call to
`resume_own_room()` a few lines later in `app.py` — the identical call a
restart with no redarken in flight makes, for the identical reason: the
record says SPECTRA owns, so she reactivates.

────────────────────────────────────────────────────────────────────────────
WHAT NEVER HAPPENS HERE
────────────────────────────────────────────────────────────────────────────

No pre-take ping, no pre-take settle, no `pretake_ping` import at all. A
held room was never released, so there is nothing of River's snapshot watch
to tell and nothing for her to photograph — `night_window.py`'s own window
(the sconce mains) still opens and closes around a redarkened night exactly
as it does around a self-taken or an unchanged one, independently, through
its own marker.

No announcement to River and no new field on the polled `take` surface.
House's own instruction: "River hears nothing new unless you judge it
needed," and a released ping (the one event that WOULD start her bedtime
restore) is never sent, because this room is never released. The night's
own record still carries what happened, under its own `redarken` key, for
the morning read — `night_run.NightRun.redarken` and this module's result
dataclasses below are the binding shape."""
from __future__ import annotations

import json
import logging
import os
import tempfile
import time
from dataclasses import dataclass, field
from typing import Optional

from spectra import config as scfg
from spectra.services import mapping_refusals

logger = logging.getLogger(__name__)

#: Why the redarkened room was restored — labels for a log line and a
#: record, never a branch. `night_take.WHY_*`'s own discipline, and the SAME
#: WORDS (so a reader never has to learn a second vocabulary for the same
#: four facts about how a night ended).
WHY_FINISHED = "finished"
WHY_ABORTED = "aborted"
WHY_MORNING = "morning-routine"
WHY_CRASH = "crash-recovery"


def _snapshot_path(path=None):
    return path or scfg.NIGHT_REDARKEN_FILE


def _atomic_write(path, body: dict) -> None:
    os.makedirs(os.path.dirname(str(path)) or ".", exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(str(path)) or ".",
                               prefix="night-redarken", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(body, fh, indent=2)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def save_snapshot(*, run_id: str, path=None) -> dict:
    """Record that a redarken is starting, BEFORE the engine goes dark — a
    crash between this write and the darkening is recoverable exactly like
    a crash mid-night."""
    body = {"run_id": run_id, "darkened_at": time.time()}
    _atomic_write(_snapshot_path(path), body)
    return body


def load_snapshot(path=None) -> Optional[dict]:
    p = _snapshot_path(path)
    try:
        if not os.path.exists(p):
            return None
        with open(p, "r", encoding="utf-8") as fh:
            body = json.load(fh)
    except Exception:                                   # noqa: BLE001
        logger.exception("night redarken: unreadable snapshot %s", p)
        return None
    return body or None


def clear_snapshot(path=None) -> bool:
    p = _snapshot_path(path)
    if not os.path.exists(p):
        return False
    os.unlink(p)
    return True


def holding(path=None) -> bool:
    """Whether a held room is being kept dark for a night RIGHT NOW,
    according to the durable record. A stat, not a parse —
    `night_take.holding()`'s own reason: this is read on every exit path and
    at cold start, and the presence of the file is the whole question
    there."""
    p = _snapshot_path(path)
    try:
        return os.stat(p).st_size > 0
    except OSError:
        return False


def _default_sides():
    from spectra.services import handover as handover_mod
    return handover_mod.SpectraSide, handover_mod.resume_own_room


@dataclass
class RedarkenResult:
    """What the darken did, in the shape the night's record carries it."""
    darkened: bool = False
    darkened_at: float = 0.0
    detail: str = ""
    #: `mapping_refusals`' own sentence when the darken could not happen. A
    #: darken that refuses is a DECLINED night, never a half-dark room —
    #: `darken()` always tries to leave the room exactly as it found it on
    #: any failure, same as `night_take.take_room`'s own promise.
    refusal: str = ""
    #: `take_scope.ScopeOutcome.as_dict()` — which fixtures this redarken
    #: was allowed to touch at all, and why (HOUS-319-1 revision round 2,
    #: item 2). `{}` on a darken that could not see a scope at all (which
    #: resolves to the whole room, exactly like a self-take's own `{}`).
    scope: dict = field(default_factory=dict)
    #: Which declared-config virtuals came up driving black — `TakeResult`'s
    #: own `blacked_out` field, same meaning, same source
    #: (`live.blacked_out`).
    blacked_out: list = field(default_factory=list)
    #: Which virtuals the scope held back entirely — empty since revision
    #: round 3, item C (HOUS-319-3): a redarken no longer holds anything
    #: back at all, so a `scope` resolved before round 3 never leaves a
    #: fixture unstreamed. Kept (always `[]` now) only so an old record
    #: read back still has the key.
    held_back: list = field(default_factory=list)
    #: Which virtuals stayed on their ORDINARY stored effect instead of
    #: blacking out — every out-of-scope virtual, since round 3, item C:
    #: this is what keeps an out-of-scope WLED's own realtime timeout from
    #: lapsing and falling back to a DIFFERENT, uncorrected look for the
    #: rest of the night. `TakeResult` has no equivalent field — a self-
    #: taken night's own quiet take has no out-of-scope virtuals to keep
    #: lit, since the room was already released before it runs.
    kept_on_stored_effect: list = field(default_factory=list)
    announce: list = field(default_factory=list)

    def as_dict(self) -> dict:
        return {"redarkened": self.darkened, "darkened_at": self.darkened_at,
                "detail": self.detail, "refusal": self.refusal,
                "scope": dict(self.scope),
                "blacked_out": list(self.blacked_out),
                "held_back": list(self.held_back),
                "kept_on_stored_effect": list(self.kept_on_stored_effect),
                "announce": list(self.announce)}


async def darken(run_id: str, *, side_cls=None, scope=None) -> RedarkenResult:
    """PUT A HELD ROOM'S SHOW ON PAPER FOR THE NIGHT. Never raises: a darken
    that cannot happen comes back as a refusal with a sentence, and the
    caller declines the night — the room is left exactly as this call found
    it, live and driving.

    `side_cls` is `handover.SpectraSide` by default, overridable for a test
    that needs to see the calls without building a live stack.

    `scope` is a `take_scope.ScopeOutcome` (or `None`, the whole room) —
    the SAME object `night_run.start()` already resolved from the night's
    declared items before deciding whether a take or a redarken was needed,
    threaded through unchanged. Revision round 2, item 2: a quiet redarken
    with no scope brought every config virtual up driving black, including
    Hue areas a living-room night has no business touching and areas the
    house mode holds frozen — a larger footprint than the self-take's own,
    which item 2 of the original request said this must not exceed.

    Revision round 3, item C (HOUS-319-3): item 2's own fix held every
    out-of-scope virtual back entirely, exactly like `night_take.
    take_room`'s own quiet take — but that take's room was already
    RELEASED, so an out-of-scope fixture there was not being actively
    streamed to in the first place. Here the room was LIVE a moment ago:
    an out-of-scope WLED's own realtime timeout (2.5-50s on the fixtures
    read for this request) then lapses with nothing refreshing it, and it
    falls back to ITS OWN stored preset — a second, uncorrected visible
    change for the rest of a night the house layer spends in standby
    (item 3), which a self-taken night never causes. So a redarken with a
    resolvable scope now activates EVERY virtual — `blackout_scope`
    (fx/virtuals.py deviation #112) narrows the BLACK effect to the
    in-scope set; everything else keeps its ordinary stored effect and
    stays streamed to, with a Hue area the house mode holds frozen
    (handover.SpectraSide.activate) left exactly as held. A redarken with
    NO resolvable scope keeps round 2's own fallback: every virtual blacks
    out, same as a self-take, since there is no scope to narrow against.

    Revision round 2, item 1: BOTH transitions here (`deactivate()` before
    the quiet load, and `restore()`'s own `deactivate()` before the real one
    comes back) pass `hold_last_frame=True`, so no WLED is told to let go of
    its realtime stream and blink to its underlying preset, and no Hue
    stream is torn down, in the gap between the two stacks — the room's
    OWN fixtures hold their last frame exactly like a planned restart does
    (`fx/VENDOR.md` #45), and the instant the quiet stack's first frame
    (zeros) flushes, nothing has blinked in between. This is strictly
    narrower than a bare deactivate: a fixture inside scope still goes dark
    on the quiet load's own first frame, exactly as before; only the GAP
    between the two stacks stops blinking."""
    from spectra.services import handover as handover_mod

    side_cls = side_cls or handover_mod.SpectraSide
    narrowed = getattr(scope, "scope", None)
    virtual_scope = narrowed.virtual_ids if narrowed is not None else None
    scope_record = scope.as_dict() if scope is not None else {}
    save_snapshot(run_id=run_id)
    try:
        await side_cls().deactivate(hold_last_frame=True)
        await side_cls(quiet=True,
                       blackout_scope=virtual_scope).activate()
    except Exception as exc:                            # noqa: BLE001
        logger.exception("night redarken: could not darken the held room")
        # BEST-EFFORT, NOT A STRANDED ROOM. A darken that fails partway
        # (torn down, never came back up quiet) must not leave the room
        # dark all night with nothing measuring it — the same "the worst
        # case is the status quo" property the self-take's own failure
        # path keeps.
        try:
            await handover_mod.resume_own_room(side_cls())
        except Exception:                                # noqa: BLE001
            logger.critical("night redarken: the room could not be restored "
                            "after a failed darken either — it may be dark "
                            "and unmeasured until the next take-back",
                            exc_info=True)
        clear_snapshot()
        return RedarkenResult(
            refusal="redarken_failed", scope=scope_record,
            detail=mapping_refusals.night_redarken_failed(exc))
    from spectra.services.live_host import live
    darkened_at = time.time()
    detail = mapping_refusals.night_redarkened_the_room()
    result = RedarkenResult(darkened=True, darkened_at=darkened_at,
                            detail=detail, scope=scope_record,
                            blacked_out=list(getattr(live, "blacked_out",
                                                     [])),
                            held_back=list(getattr(live, "held_back", [])),
                            kept_on_stored_effect=list(
                                getattr(live, "kept_on_stored_effect", [])))
    result.announce.append({"event": "redarkened", "at": darkened_at,
                            "detail": detail})
    logger.warning("night redarken: held room put on paper for night %s",
                   run_id)
    return result


@dataclass
class RestoreResult:
    restored: bool = False
    at: float = 0.0
    why: str = ""
    detail: str = ""
    verified: bool = False
    announce: list = field(default_factory=list)

    def as_dict(self) -> dict:
        return {"restored": self.restored, "restored_at": self.at,
                "why": self.why, "detail": self.detail,
                "verified": self.verified, "announce": list(self.announce)}


async def restore(*, why: str, run_id: str = "", side_cls=None,
                  resume=None) -> RestoreResult:
    """GIVE THE SHOW BACK TO THE HOUSE'S CURRENT MODE. Gated on the
    snapshot, never on the current engine state: this restores exactly what
    this module darkened, and a night that ran on a room never redarkened
    (an ordinary take, or a room that was already dark) returns
    `restored=False` having done nothing.

    IDEMPOTENT, AND SINGLE-ENTRY (HOUS-319-1 revision round 2, item 5): the
    abort path and the run task's own finish both call this, in an order
    nothing guarantees, and `restore_held_room()`'s own `holding()` check
    cannot by itself stop both callers reading it True before either has
    torn anything down — two teardowns and two activations racing the same
    stack. So the snapshot is CLAIMED here, by `clear_snapshot()`'s own
    return value, before anything is touched: `clear_snapshot()` runs with
    no `await` inside it, so on asyncio's single-threaded event loop no
    second caller can observe the file between the check and the unlink —
    exactly one caller's `clear_snapshot()` call can return `True` for a
    given snapshot, and that caller is the one and only one that proceeds.
    A second, losing caller sees `False` and returns the same no-op this
    function already returns for a night that never redarkened.

    Never raises. `resume_own_room()`'s own False (a readiness gate refused,
    or activation raised) is reported as `verified=False` rather than
    hidden — the house stays dark-but-owned exactly as a plain restart with
    a broken config would, and this says so instead of claiming a restore
    that did not land."""
    if not holding():
        return RestoreResult(why=why)
    if not clear_snapshot():
        # LOST THE CLAIM: another caller's `clear_snapshot()` already won
        # between our `holding()` read above and this line. Its restore is
        # the room's one and only restore for this night; ours is a no-op.
        return RestoreResult(why=why)
    from spectra.services import handover as handover_mod

    side_cls = side_cls or handover_mod.SpectraSide
    resume = resume or handover_mod.resume_own_room
    at = time.time()
    try:
        # `hold_last_frame=True` — revision round 2, item 1: the quiet
        # stack's own teardown must not blink a WLED to its underlying
        # preset or drop the Hue stream before the real stack's first
        # frame lands; see `darken()`'s own docstring for the full
        # reasoning, which applies identically here.
        await side_cls().deactivate(hold_last_frame=True)
        verified = bool(await resume(side_cls()))
    except Exception:                                   # noqa: BLE001
        logger.exception("night redarken: restoring the held room raised")
        verified = False
    detail = mapping_refusals.night_redarken_restored(why, verified=verified)
    result = RestoreResult(restored=True, at=at, why=why, detail=detail,
                           verified=verified)
    result.announce.append({"event": "restored", "at": at, "why": why,
                            "verified": verified, "detail": detail})
    (logger.warning if verified else logger.critical)(
        "night redarken: held room restored (%s)%s", why,
        "" if verified else " — NOT VERIFIED (see resume_own_room's own log)")
    return result


def merge_announcement(redarken: dict, restored: dict) -> dict:
    """Fold a restore's result into a night's `redarken` block WITHOUT
    losing the darken's own announcement — `night_take.merge_announcement`'s
    exact shape, kept as a second copy rather than a shared import because
    `redarken` and `take` are different record keys and a generic version
    buys nothing a one-line duplicate doesn't."""
    out = dict(redarken or {})
    restored = dict(restored or {})
    incoming = restored.pop("announce", [])
    out.update(restored)
    out["announce"] = list(out.get("announce") or []) + list(incoming)
    return out


@dataclass
class RecoveryResult:
    recovered: bool = False
    run_id: str = ""
    held_for_s: float = 0.0
    detail: str = ""
    night: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {"recovered": self.recovered, "run_id": self.run_id,
                "held_for_s": round(self.held_for_s, 1),
                "detail": self.detail, "night": dict(self.night)}


async def recover_orphaned_redarken(*, stamp=None) -> RecoveryResult:
    """CROSS-CRASH BOOKKEEPING, SPLIT IN TWO (HOUS-319-1 revision round 2,
    item 4) — the room itself is given back to the house's current mode by
    the cold start's own, pre-existing call to `handover.resume_own_room()`
    a few lines after this runs (`spectra/app.py`'s lifespan), because
    ownership was never touched by a redarken and that call already
    reactivates any room the record says SPECTRA owns. THIS function runs
    BEFORE that call and therefore cannot yet know whether it will succeed
    — so it stamps the orphaned night's record FAILED-BY-CRASH with its
    `redarken` block read `restored=False, verified=False` (an honest
    "not yet known", never a claim of a restore that has not happened) and
    drops the snapshot. `confirm_crash_resume()` below is the other half:
    called AFTER `resume_own_room()` actually runs, with its real result,
    to re-stamp the SAME record with what in fact happened.

    Called from `night_run.recover_orphaned_night()`, which runs before
    `resume_own_room()` for the same reason `night_take.recover_orphaned_take()`
    does — this module's own bookkeeping belongs ahead of anything that
    might act on the record it is about to correct, even though, unlike the
    self-take, nothing here would be WRONG if the order were reversed (no
    ownership transfer, nothing re-lit by this call). A no-op with nothing
    on disk, which is every ordinary start."""
    if not holding():
        return RecoveryResult()
    snapshot = load_snapshot() or {}
    run_id = str(snapshot.get("run_id") or "")
    darkened_at = float(snapshot.get("darkened_at") or 0.0)
    held_for = max(0.0, time.time() - darkened_at) if darkened_at else 0.0
    detail = mapping_refusals.night_redarken_crashed(run_id, held_for)
    logger.critical("night redarken: ORPHANED HELD-ROOM REDARKEN found at "
                    "startup (run %s, dark %.0fs) — ownership was never "
                    "touched; the ordinary resume brings the show back",
                    run_id or "?", held_for)
    clear_snapshot()
    result = RecoveryResult(recovered=True, run_id=run_id,
                            held_for_s=held_for, detail=detail)
    from spectra.services import night_run
    stamp = stamp or night_run.stamp_crashed_night
    # NOT YET KNOWN. `resume_own_room()` has not run yet — see
    # `confirm_crash_resume()`, which re-stamps this with the real outcome
    # once it has.
    pending_announce = {"restored": False, "restored_at": 0.0,
                        "why": WHY_CRASH, "detail": detail,
                        "verified": False,
                        "announce": [{"event": "restore_pending",
                                     "at": time.time(), "why": WHY_CRASH,
                                     "detail": detail}]}
    try:
        result.night = stamp(run_id, detail, redarken=pending_announce) or {}
    except Exception:                                   # noqa: BLE001
        logger.exception("night redarken: could not stamp the orphaned "
                         "night %s — the record is left as it was", run_id)
    return result


async def confirm_crash_resume(run_id: str, verified: bool, *,
                               stamp=None) -> None:
    """THE OTHER HALF of `recover_orphaned_redarken()`'s bookkeeping
    (HOUS-319-1 revision round 2, item 4) — called from `spectra/app.py`'s
    lifespan immediately AFTER `handover.resume_own_room()` has actually
    run, with its real boolean result, so the orphaned night's `redarken`
    block stops reading "not yet known" and reads what in fact happened.

    ROUTED THROUGH `night_run.confirm_crashed_redarken()`, NOT
    `stamp_crashed_night()` (round 3, item 4): by the time this runs, the
    record `recover_orphaned_redarken()` stamped moments earlier already
    reads `state=failed`, so `stamp_crashed_night()`'s own STATE_RUNNING
    guard would silently refuse this update every time — it is a dedicated
    update path for exactly this already-crashed, already-matched record.

    A no-op with an empty `run_id` — `recover_orphaned_redarken()` found
    nothing on disk, so there is no record to confirm. Never raises: a
    stamp failure here is logged and nothing else, the same discipline
    `recover_orphaned_redarken()` itself keeps — the room's own state
    (verified or not) is already final by the time this runs; only the
    PAPERWORK can still fail."""
    if not run_id:
        return
    at = time.time()
    detail = mapping_refusals.night_redarken_restored(WHY_CRASH,
                                                       verified=verified)
    restore_announce = {"restored": True, "restored_at": at,
                        "why": WHY_CRASH, "detail": detail,
                        "verified": verified,
                        "announce": [{"event": "restored", "at": at,
                                     "why": WHY_CRASH, "verified": verified,
                                     "detail": detail}]}
    from spectra.services import night_run
    stamp = stamp or night_run.confirm_crashed_redarken
    try:
        stamp(run_id, detail, restore_announce)
    except Exception:                                   # noqa: BLE001
        logger.exception("night redarken: could not confirm the orphaned "
                         "night %s's resume outcome — the record stays "
                         "at 'not yet known'", run_id)
