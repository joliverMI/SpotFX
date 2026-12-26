"""THE NIGHT RUN — Home Assistant pushes one event when he has been asleep
for half an hour, and the declared capture queue works through the night.

THE BOTTLENECK THIS REMOVES, one layer above the one `capture_queue` removed:
that module took the PRESSING out of a capture run; this takes the STAYING
UP out of it. Every overnight run so far began with him personally setting a
session up before bed, so every capture experiment still queued behind his
evenings. His `Sleeping` helper going on for thirty continuous minutes is a
better signal than a person, and Home Assistant already has it.

    POST /api/night-run/start   {"event": "sleep-window-start", "ts": ...,
                                 "source": "home-assistant"}
    POST /api/night-run/abort   {"event": "sleep-ended" | ..., "ts": ...}
    GET  /api/night-run/would-start the PREFLIGHT (below)
    GET  /api/night-run/fixtures    the two lists the morning backstop needs
    GET/PUT /api/night-run/queue    the declaration

ASK FIRST, PREPARE ONLY ON YES. His house prepares before it starts a night
— River's side fires the "Dark Music" envelope, then pushes start — so on
2026-09-01 the envelope fired, the start declined by name (no declared
queue: the DESIGNED outcome), and his house sat lit while he slept.
`would_start` is the fix's half on this side: a pure read answering the
exact gates a start applies, computed BY THE SAME FUNCTION the start calls
(`evaluate_start`). See that function's own section for why one
implementation is structural here rather than tidiness.

HE PUSHES; WE NEVER POLL. Nothing in this module or its route reaches out to
Home Assistant, on any cadence, for any reason. The events arrive and the
reads are answered. That was an explicit instruction and it is also the
whole reason the seam is cheap enough to leave running.

────────────────────────────────────────────────────────────────────────────
THE BOUNDARY — the one thing in this file that is not negotiable.
────────────────────────────────────────────────────────────────────────────

A START EVENT ARRIVING WHILE SPECTRA DOES NOT ALREADY HOLD THE ROOM IS
DECLINED, by name, recorded, and nothing else happens. It does not take the
room. It does not request a handover. It does not queue itself behind one.
The Admiral's word, embedded on the order: the night trigger gets NO
room-take exception, ever — "it does not help itself to his room while he
sleeps. That boundary is worth more than an occasional missed night."

A DECLINE IS A NORMAL RECORDED OUTCOME, not an error and not a failure. It
is written to `night_runs.json` with `mapping_refusals.night_not_owned`'s
own sentence, which is what makes "did last night run?" a read rather than a
silence indistinguishable from the seam being broken. Home Assistant is told
nothing beyond the refusal; River's own takeover queue records the miss.

────────────────────────────────────────────────────────────────────────────
WHAT IT REUSES, AND WHY IT ADDS NO GATE OF ITS OWN
────────────────────────────────────────────────────────────────────────────

Everything a run does goes through `capture_runs`, exactly as the button and
the daytime queue do: the exposure lock, the ownership refusal, the hold
ceiling, the one-run-at-a-time lock, the pose rules. There is no "night
mode" a run behaves differently under, and this module can acquire no
capability a person pressing Start does not have. That is deliberate and it
is the same reasoning `capture_runs`' own docstring gives for existing.

The queue is `capture_queue`'s, run through `run_queue` (rather than
`start`) so completion is a plain await instead of something to watch.

ABORT is `mapping_session`'s own `run_abort` plus `capture_queue.stop()`
plus `flare_preview_hold.close_hold()` — three pieces of existing machinery,
no fourth invented. Setting `run_abort` is what stops the run in flight at
its next emitter boundary WITH ITS PARTIALS KEPT (`room_mapping` checks it
before every capture and reports `partial`); `stop()` is what keeps the
remaining items from starting; `close_hold()` is what actually hands his
room back. A short bounded grace lets the run land its own revert first,
because that is the tidier of the two paths — and then the hold is closed
regardless, because "a touched house is his house" outranks tidiness.

────────────────────────────────────────────────────────────────────────────
TWO THINGS THIS OWNS THAT NOTHING ELSE DID
────────────────────────────────────────────────────────────────────────────

POWER (`night_power.py`): at 1am his fixtures may be switched off, and a
capture of an unlit fixture is a photograph, not a footprint. The run turns
on exactly the fixtures it is about to drive and puts his switch back in a
`finally` — power only, never a brightness (a WLED's brightness is Home
Assistant's; a dim fixture is recorded as a request for him to raise it in
Home Assistant, the night's `brightness` block). That
module's docstring carries what was ESTABLISHED about a powered-off WLED
under a realtime stream and, more importantly, what was not.

THE HONEST EXIT (`night_exit.py`): at the end of every night — normal, ended
by his morning, AND aborted — every fixture is read back AT THE EMITTED
LIGHT and the report names what is dark, what still emits and why. A mode
read is not verification. This is the standard's first application and the
report is part of the run record, not a log line.

────────────────────────────────────────────────────────────────────────────
TWO THINGS THIS DELIBERATELY DOES NOT OWN
────────────────────────────────────────────────────────────────────────────

THE HOUSE LIGHTS ARE HOME ASSISTANT'S. His house has an HA scene "Dark
Music" that darkens everything EXCEPT the SPECTRA-controlled fixtures;
River's side fires it before sending start and restores it after the run
ends. NOTHING HERE FIRES A HOUSE SCENE, touches a house light, or assumes
one is off. The envelope is somebody else's act.

And it is NOT a substitute for checking, by the captain's explicit order:
the emitted-light verification stays mandatory, and a fixture found
emitting at exit is NAMED whether it is one the run drove, one the Dark-mode
shield exempts, or one of the house's that the envelope was supposed to have
darkened. An envelope that is believed rather than read is exactly the "the
setting is not the light" failure this exit report exists for.

NOTHING HERE KNOWS WHERE THE CAMERA IS. The capture client runs on a small
remote machine near the camera (Raspberry Pi class), not on the SPECTRA
host, and reaches this process over the network like the phone always did.
There is no localhost, no hostname and no address anywhere on this path — a
session is whatever connected, and `capture_runs.session_view()` is the only
thing asked about it. Do not bake one in.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import tempfile
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from typing import Any, Optional

from spectra import config as scfg
from spectra.services import (capture_queue, capture_runs,
                              mapping_refusals, night_calibration,
                              night_held_dark, night_take, night_window,
                              run_stop, take_scope)

logger = logging.getLogger(__name__)

#: Nights kept in the store. Each record is bounded by construction (per-item
#: summaries from `capture_queue`, one exit row per fixture), so this is a
#: history depth rather than a size guard — the same reasoning
#: `capture_queue.MAX_STORED_QUEUES` carries.
MAX_STORED_NIGHTS = 60

#: How long an abort waits for the run in flight to notice `run_abort` and
#: land its own revert before the hold is closed out from under it. Short on
#: purpose: the binding requirement is "restore his chosen dark state within
#: seconds", and letting the run finish its current emitter is a nicety, not
#: the promise.
ABORT_GRACE_S = 4.0
ABORT_POLL_S = 0.2

#: THE HARD PLANNED END — his Home Assistant morning routine runs the
#: morning flag at 05:30 HOUSE TIME and the BLINDS OPEN around 05:40.
#: Daylight in the frame is a capture CONTAMINANT, not merely an
#: interruption, so this is a bound and not a preference: no capture work is
#: ever scheduled past it, and a declared queue that cannot fit inside the
#: remaining window is refused by name before the room goes dark.
#:
#: HOUSE TIME, not UTC and not the process's locale — a systemd unit's TZ is
#: not a fact about his house. Same zone `spectra/services/sonic_usage.py`
#: anchors its own week to, for the same reason.
HOUSE_TZ = "America/New_York"
PLANNED_END_HOUR = 5
PLANNED_END_MINUTE = 30
#: What the record and every refusal call it, so the sentence and the field
#: cannot describe two different times.
PLANNED_END_LABEL = "05:30 house time"

STATE_RUNNING = "running"
STATE_COMPLETE = "complete"
STATE_ABORTED = "aborted"
#: HIS MORNING ROUTINE ended it — a PLANNED, ordinary ending, deliberately
#: not folded into `aborted`. See `mapping_refusals.night_ended_by_morning`
#: for why the two are different facts.
STATE_ENDED_BY_MORNING = "ended_by_morning"
STATE_DECLINED = "declined"
#: THE NIGHT RAN AND WHAT IT WAS DECLARED TO RUN REFUSED BY NAME — today,
#: a calibration whose pose check said the camera had moved, or an
#: amendment whose mixing gate would not vouch for the result
#: (spectra/services/night_calibration.py). DISTINCT FROM `declined`, which
#: never started and never touched the room, and from `failed`, which is an
#: unexpected error: here the seam worked, the boundary held, the room was
#: held and handed back, and the calibration's own gate said no. Folding it
#: into either would lose exactly the fact he needs at breakfast.
STATE_REFUSED = "refused"
STATE_FAILED = "failed"


def _queue_path(path=None):
    return path or scfg.NIGHT_QUEUE_FILE


def _runs_path(path=None):
    return path or scfg.NIGHT_RUNS_FILE


def _atomic_write(path, body: dict) -> None:
    os.makedirs(os.path.dirname(str(path)) or ".", exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(str(path)) or ".",
                               prefix="night-run", suffix=".tmp")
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


# ── the declaration ────────────────────────────────────────────────────────

def declared(path=None) -> bool:
    """Whether a night queue is declared, WITHOUT parsing it. On the
    `engine.status()` poll path, which answers every few seconds — the
    presence of a file is the whole question there."""
    p = _queue_path(path)
    try:
        return os.stat(p).st_size > 0
    except OSError:
        return False


def load_declaration(path=None) -> Optional[dict]:
    """The night queue he declared in advance, or None.

    A DECLARATION, not a composition: the list is fixed while he is awake
    and has hours to fix a typo in it, rather than being assembled by
    something at 1am on the item nobody reads. `capture_queue.parse_items`
    is the one validator, so a night queue and a daytime queue cannot drift
    into two dialects.

    TWO SHAPES, ONE FILE. Either a plain `items` list, or a
    `calibration_id` (with an optional `amend`) naming a CALIBRATION to run
    — `spectra/services/night_calibration.py` is the binding statement for
    the second. Never both: that is refused at declaration time."""
    p = _queue_path(path)
    try:
        if not os.path.exists(p):
            return None
        with open(p, "r", encoding="utf-8") as fh:
            body = json.load(fh)
    except Exception:                                   # noqa: BLE001
        logger.exception("night run: unreadable night queue %s", p)
        return None
    body = body or {}
    if not body.get("items") and not body.get("calibration_id"):
        return None
    return body


def save_declaration(label: str, items: Optional[list[dict]] = None,
                     path=None, *, calibration_id: str = "",
                     amend: Optional[dict] = None,
                     force: bool = False) -> dict:
    """Store a declared night queue, VALIDATED FIRST. Raises ValueError with
    the offending layer's OWN sentence when it will not parse — refusing a
    typo at declaration is the entire reason this is declared ahead, while
    he is awake and has hours to fix it.

    A CALIBRATION DECLARATION IS VALIDATED THE WHOLE WAY DOWN, not merely
    stored: the calibration must exist, it must declare something, an
    amendment's named items must be ones it declares, and what comes out
    must satisfy `capture_queue.parse_items` — the one validator, reached
    through `night_calibration.resolve`, which is the same path the run
    itself takes. So "declared at 10pm, refuses at 1am for a reason he could
    have seen" is closed by construction rather than by care."""
    body: dict = {"label": str(label or ""), "declared_at": time.time()}
    if calibration_id:
        target = night_calibration.parse_target(
            {"calibration_id": calibration_id, "amend": amend,
             "force": force, "items": items or []})
        if target.refusal:
            raise ValueError(target.refusal)
        resolved = night_calibration.resolve(target)
        if resolved.refusal:
            raise ValueError(resolved.refusal)
        body.update({"calibration_id": target.calibration_id,
                     "force": target.force})
        if target.mode == night_calibration.MODE_AMEND:
            body["amend"] = {"items": list(target.items),
                             "overrides": dict(target.overrides),
                             "whole_carrier": target.whole_carrier}
    else:
        capture_queue.parse_items(items)                # refuses, or returns
        body["items"] = list(items or [])
    _atomic_write(_queue_path(path), body)
    return body


def clear_declaration(path=None) -> bool:
    p = _queue_path(path)
    if not os.path.exists(p):
        return False
    os.unlink(p)
    return True


# ── the sleep window a declaration covers, and whether it is used up ───────
#
# A declared order covers only the FIRST sleep window after it was
# declared (HOUS-292-1, the Admiral's approval on request HOUS-292-1). A
# "window" is house-local time from `SLEEP_WINDOW_START_HOUR` (noon) on day
# D to `PLANNED_END` on day D+1 — the SAME house clock `planned_end_at`
# already anchors to, so the two can never disagree about what day it is.
# A declaration made at time t covers the window that CONTAINS t, or, if t
# falls between `PLANNED_END` and noon (the small gap his morning leaves
# before a declaration for TONIGHT would make sense), the window starting
# that same noon — so a 10am re-declaration is never read as covering the
# night that just ended.
#
# WHY NOON: nothing about his house changes at noon, which is exactly why
# it is a safe boundary — a declaration made at any hour of his working day
# names the window that starts that evening, and a declaration made in the
# small hours names the window that is already open rather than one that
# starts twelve hours later.

SLEEP_WINDOW_START_HOUR = 12
SLEEP_WINDOW_START_MINUTE = 0


def _house_dt_label(ts: float) -> str:
    """A timestamp, read in house time — for the one sentence
    (`night_declaration_stale`) that must name WHICH window passed rather
    than only repeating `PLANNED_END_LABEL`'s bare "05:30", which says
    nothing about a window that may be months stale."""
    tz = ZoneInfo(HOUSE_TZ)
    local = datetime.fromtimestamp(ts, tz)
    return local.strftime("%Y-%m-%d %H:%M house time")


def _window_bounds(declared_at: float) -> tuple[float, float]:
    """The one sleep window `declared_at` covers, as `(start, end)` epoch
    timestamps — house-local noon on day D to `PLANNED_END` on day D+1.

    `PLANNED_END_HOUR:PLANNED_END_MINUTE` is the dividing line between
    "this is still last night's small hours" and "this is today's day":
    a timestamp at or after it belongs to the window starting THAT day's
    noon; one before it belongs to the window that started the PREVIOUS
    day's noon. `planned_end_at` draws the same line for the same reason —
    this is that function's own boundary, read backwards."""
    tz = ZoneInfo(HOUSE_TZ)
    local = datetime.fromtimestamp(declared_at, tz)
    cutoff = local.replace(hour=PLANNED_END_HOUR, minute=PLANNED_END_MINUTE,
                           second=0, microsecond=0)
    start_date = local.date() if local >= cutoff \
        else local.date() - timedelta(days=1)
    start = datetime(start_date.year, start_date.month, start_date.day,
                     SLEEP_WINDOW_START_HOUR, SLEEP_WINDOW_START_MINUTE,
                     tzinfo=tz)
    end_date = start_date + timedelta(days=1)
    end = datetime(end_date.year, end_date.month, end_date.day,
                   PLANNED_END_HOUR, PLANNED_END_MINUTE, tzinfo=tz)
    return start.timestamp(), end.timestamp()


#: Decline reasons a declaration's SPEND never counts against — neither is
#: a fact about the ORDER, so a later try in the same window must still be
#: able to run it. Kept as one tuple so `evaluate_start`, `_decline` and the
#: tests that prove them all read the same list.
SPEND_EXEMPT_REFUSALS = ("not_owned", "no_instrument")

#: Decline reasons that are ABOUT THE DECLARATION'S OWN STALENESS/SPEND
#: state rather than about this attempt — re-marking either as spent would
#: be a no-op on a record that is already closed out, and reading one as
#: itself "spent" would be circular.
_STALENESS_REFUSALS = ("declaration_stale", "declaration_spent")


def declaration_window(declaration: dict, *, now: Optional[float] = None) -> dict:
    """What `declaration` covers, and whether it is still good for a run —
    published on `GET /night-run/queue` and consulted by `evaluate_start`'s
    own gate, through this one function, so the two can never disagree.

    `stale` is `declared_at > 0` is true and `now` is past the window's own
    end. `spent` is whatever `spent_by` the declaration itself carries —
    written by `_mark_spent`, through the declaration's OWN persistence,
    never through `save_declaration` (which would reset `declared_at` and
    make a spent order read as freshly declared)."""
    declared_at = float(declaration.get("declared_at") or 0.0)
    now = now if now is not None else time.time()
    if not declared_at:
        return {"window_start": 0.0, "window_end": 0.0, "stale": False,
               "spent": False, "spent_by": {}}
    start, end = _window_bounds(declared_at)
    spent_by = dict(declaration.get("spent_by") or {})
    return {"window_start": start, "window_end": end,
            "stale": now > end, "spent": bool(spent_by),
            "spent_by": spent_by}


def _mark_spent(run_id: str, reason: str, path=None) -> None:
    """Record, ON THE DECLARATION ITSELF, that this attempt spent it — the
    raw dict's `spent_by` field only, mutated in place and nothing else
    touched (AGENTS.md's own rule: a write path must never silently
    re-shape the rest of what it did not mean to change). Never raises: a
    night that could not record its own spend must still be allowed to have
    run."""
    p = _queue_path(path)
    try:
        with open(p, "r", encoding="utf-8") as fh:
            body = json.load(fh)
    except Exception:                                      # noqa: BLE001
        logger.exception("night run: could not mark the declaration spent")
        return
    body["spent_by"] = {"run_id": run_id, "reason": reason}
    _atomic_write(p, body)


# ── the record ─────────────────────────────────────────────────────────────

@dataclass
class NightRun:
    id: str
    state: str
    #: The event that started (or declined) this night, verbatim.
    trigger: dict = field(default_factory=dict)
    started: float = 0.0
    ended: float = 0.0
    #: `mapping_refusals`' own sentence when this night declined or aborted.
    detail: str = ""
    #: the machine word — "not_owned", "no_declared_queue", "already_running"
    refusal: str = ""
    label: str = ""
    #: The fixtures this run took: [{id, name, address, virtuals}].
    fixtures: list[dict] = field(default_factory=list)
    #: What `night_power.owned` did, per fixture.
    power: dict = field(default_factory=dict)
    #: Each run fixture's own master brightness, READ once it is powered —
    #: never written (a WLED's brightness is Home Assistant's, 2026-10-12).
    #: {"readings": [...], "request": "<raise X in Home Assistant…>"}; the
    #: request is what the morning read puts on his list.
    brightness: dict = field(default_factory=dict)
    #: What the declared queue was priced at, and against how much of the
    #: night was left — the planned-end bound, recorded whether it passed
    #: or refused.
    price: dict = field(default_factory=dict)
    #: THE HARD PLANNED END this night was measured against.
    planned_end: float = 0.0
    #: The queue record, as `capture_queue.QueueRun.as_dict()` writes it.
    queue: dict = field(default_factory=dict)
    #: THE HONEST EXIT — every fixture read back at the emitted light.
    exit_report: dict = field(default_factory=dict)
    #: Aborted nights only: who touched what.
    abort: dict = field(default_factory=dict)
    #: THE TERMINAL DECISION `abort()` already knows the instant it is
    #: called — `end_state` and `detail`, staged here BEFORE its first
    #: await so `_finish()`'s own fallback (reached the instant `_work()`'s
    #: task sees its capture resolve, with none of `abort()`'s remaining
    #: awaits ahead of it) can apply the SAME outcome instead of defaulting
    #: to STATE_COMPLETE. Never read outside `abort()`/`_finish()` and
    #: deliberately NOT in `as_dict()` — it names a decision still in
    #: flight, not a fact about the night yet; `run.state` itself still
    #: only flips once the room is actually back, exactly as before.
    pending_stop: dict = field(default_factory=dict)
    #: WHICH CALIBRATION THIS NIGHT RAN, and how its one lineage entry
    #: landed — `night_calibration.record()`. Empty for a plain item-list
    #: night. A LINK AND A VERDICT, never a copy of the lineage: the
    #: measurements live in the calibration's own file, which is the one
    #: that is never pruned, and this store is bounded.
    calibration: dict = field(default_factory=dict)
    #: WHETHER THIS NIGHT TOOK THE ROOM ITSELF, AND WHEN IT GAVE IT BACK —
    #: the Admiral's Order 22 read for a sleeping house, both ends,
    #: timestamped, silent. Empty on every night that ran on a room SPECTRA
    #: already held (and on every night at all while the self-take lever is
    #: absent). `spectra/services/night_take.py` is the binding statement;
    #: `status_brief()` publishes the small version of this for River's HA
    #: sensors to render into a morning he can read.
    take: dict = field(default_factory=dict)
    #: WHETHER THIS NIGHT REDARKENED A ROOM SPECTRA ALREADY HELD, AND WHEN
    #: IT WAS RESTORED (HOUS-319-1) — `spectra/services/night_held_dark.py`
    #: is the binding statement. NEVER a take and never a release: SPECTRA
    #: owns the room before, during and after. Empty on every night that
    #: self-took a released room (`take` above, not this), and on every
    #: night that ran on an already-dark held room.
    redarken: dict = field(default_factory=dict)
    #: THE WINDOW River was asked to open for this night, and how it closed
    #: — `pretake_ping.WindowResult.as_dict()` plus the close's own record.
    #: Empty on every host with no River configured, which is the whole
    #: inertness property. `spectra/services/night_window.py` is the binding
    #: statement; the FIXTURES block inside it is what a reader wants at
    #: breakfast, because it says which of his lights actually came up.
    window: dict = field(default_factory=dict)
    #: THE LIVE INSTRUMENTS, captured before the room is given back.
    #: Deliberately NOT in `as_dict` — these are driver objects, not a
    #: record. Releasing tears the live stack down, so the honest exit
    #: report's only chance to read fixtures at the light is through handles
    #: taken while the stack was still up. None on every non-self-taken
    #: night, where `build_exit` reads the live stack as it always did.
    instruments: Any = None

    def as_dict(self) -> dict:
        return {"run_id": self.id, "state": self.state,
                "trigger": dict(self.trigger), "started": self.started,
                "ended": self.ended, "detail": self.detail,
                "refusal": self.refusal, "label": self.label,
                "fixtures": list(self.fixtures), "power": dict(self.power),
                "brightness": dict(self.brightness),
                "price": dict(self.price), "planned_end": self.planned_end,
                "planned_end_label": PLANNED_END_LABEL,
                "queue": dict(self.queue), "exit": dict(self.exit_report),
                "abort": dict(self.abort),
                "calibration": dict(self.calibration),
                "take": dict(self.take), "redarken": dict(self.redarken),
                "window": dict(self.window)}


def load_nights(path=None) -> list[dict]:
    p = _runs_path(path)
    try:
        if not os.path.exists(p):
            return []
        with open(p, "r", encoding="utf-8") as fh:
            return list(json.load(fh).get("nights") or [])
    except Exception:                                   # noqa: BLE001
        logger.exception("night run: unreadable store %s", p)
        return []


def save_night(run: NightRun, path=None) -> dict:
    """Write this night's record, replacing its own entry in place.

    Written at EVERY transition (declined, started, each queue item via the
    queue's own persist, aborted, finished) rather than at the end, for
    `capture_queue.save_queue`'s own reason: nobody is watching, so a night
    killed by a reboot has still explained everything it did."""
    p = _runs_path(path)
    body = run.as_dict()
    kept = [n for n in load_nights(p) if n.get("run_id") != run.id]
    kept = (kept + [body])[-MAX_STORED_NIGHTS:]
    _atomic_write(p, {"nights": kept})
    return body


# ── the one live night ─────────────────────────────────────────────────────

current: Optional[NightRun] = None
_task: Optional[asyncio.Task] = None

#: WHEN A STOP LAST ARRIVED, whether or not there was a night to stop.
#: Bumped by every `abort()`, monotonic, never reset.
#:
#: A TOUCHED HOUSE IS HIS HOUSE, and the self-taking night widened the one
#: window where that could be missed: `start()` now spends real seconds
#: TAKING the room before there is any night for an abort to stop, and
#: `capture_queue.stop()` is a no-op with nothing running. Without this, a
#: `sleep-ended` arriving while the handover was in flight would be
#: swallowed and the night would go on holding a room he had just got up
#: in. `start()` marks this before the take and re-reads it after, and a
#: stop that landed in between gives the room straight back.
_stop_mark: float = 0.0
#: …and WHICH stop it was, so the sentence for one arriving mid-take can
#: name his morning routine as an ordinary ending rather than calling it a
#: touched house. Meaningless without `_stop_mark`; read only beside it.
_stop_source: str = ""


def running() -> bool:
    return current is not None and current.state == STATE_RUNNING


def _release_stop_token() -> None:
    """Let go of the night's stop latch — BUT NEVER WHILE A NIGHT IS
    RUNNING (HOUS-372-12).

    `run_stop.current` is the one live act's token and the three places that
    release it (a start that declined, a start that threw, a night that
    finished) are all reached from code that does not know whether the token
    it is about to clear is still somebody's. The dangerous one is real: his
    house re-firing `start` while a night runs declines with
    `already_running`, and a bare release there would quietly un-gate THE
    RUNNING NIGHT — so a stop arriving a minute later would be forgotten
    again, which is the whole defect, reintroduced through its own fix.

    "A night is running" is the one condition under which the installed
    token is certainly not ours to clear, and it is cheap and local. After a
    night's terminal state is stamped this is false for that night, so
    `_finish` releases; if a NEW night has started in the meantime it is
    true, and `_finish` correctly leaves the newcomer's token alone."""
    if not running():
        run_stop.end()


#: A tiny mtime-keyed cache for the DISK path of `last_night`, and only for
#: it. `engine.status()` is polled every few seconds by his own page AND by
#: River's HA sensors, and this store holds up to `MAX_STORED_NIGHTS`
#: records each carrying an exit report per fixture — re-parsing all of that
#: on every poll is real work for an answer that only changes when a night
#: transitions. The live in-memory record always wins over this, so the
#: cache can never serve a stale answer for a night this process is running.
_disk_cache: dict = {"key": None, "night": None}


def last_night() -> Optional[dict]:
    """The current night, or the most recent one on disk. The export reads
    this: "the CURRENT/most-recent run" is one question, not two."""
    if current is not None:
        return current.as_dict()
    p = _runs_path()
    try:
        stat = os.stat(p)
        key = (str(p), stat.st_mtime_ns, stat.st_size)
    except OSError:
        _disk_cache["key"], _disk_cache["night"] = None, None
        return None
    if _disk_cache["key"] != key:
        nights = load_nights(p)
        _disk_cache["key"] = key
        _disk_cache["night"] = nights[-1] if nights else None
    return _disk_cache["night"]


# ── resolving what a night will touch ──────────────────────────────────────

def _owner() -> str:
    from fx import light_ownership
    return light_ownership.load().owner


def spectra_owns() -> bool:
    from fx import light_ownership
    return _owner() == light_ownership.SPECTRA


def _entry_row(entry: dict) -> dict:
    """One fixture, in the shape Home Assistant maps to an entity: a stable
    id, the name the fixture answers to, and the address it lives at."""
    cfg = (entry or {}).get("config") or {}
    return {"id": entry.get("id"),
            "name": cfg.get("name") or entry.get("name") or entry.get("id"),
            "address": cfg.get("ip_address") or cfg.get("destination") or "",
            "type": entry.get("type"),
            "virtuals": list(entry.get("virtuals") or [])}


async def _device_listing() -> list[dict]:
    from spectra.services import device_console
    listing = await device_console.list_devices()
    return list(listing.get("devices") or [])


def run_fixture_rows(items, device_entries: list[dict]) -> list[dict]:
    """Exactly the fixtures the declared queue will drive.

    Resolved item -> room -> the room's CARRIERS -> the devices those
    carriers' segments name, through `carriers.devices_by_carrier` — the one
    definition of that mapping in this app, reversed out of the device
    listing's own `virtuals` field, so this can never disagree with what the
    /devices page shows.

    A carrier is used rather than a virtual because a carrier is the thing
    his rooms are keyed by and four of his seven fan out to several fixtures
    at once (spectra/services/carriers.py). A run that SUBSTITUTES a direct
    virtual for a copy-mapped carrier still lights the same physical
    fixtures, so the list is unchanged by that substitution.

    WHICH CARRIERS an item drives is `take_scope.carriers_for_item` — the
    SAME function the take's own scope is computed from, so this list and
    the fixtures actually brought up cannot disagree. They used to: this
    read the room's whole carrier list while an item naming its own
    carriers drives fewer, which would attribute a lit out-of-scope fixture
    to the run in the morning report."""
    from spectra.services import carriers, light_field, take_scope
    by_carrier = carriers.devices_by_carrier(device_entries)
    seen: dict[str, dict] = {}
    for item in items or []:
        room = light_field.get_room(getattr(item, "room_id", "") or "")
        if room is None:
            continue
        for carrier_id in take_scope.carriers_for_item(
                room, getattr(item, "carrier_ids", None),
                getattr(item, "emitter_ids", None)):
            for entry in by_carrier.get(carrier_id) or []:
                did = str(entry.get("id") or "")
                if did and did not in seen:
                    seen[did] = _entry_row(entry)
    return [seen[k] for k in sorted(seen)]


def shielded_devices(device_entries: list[dict]) -> dict[str, list[str]]:
    """device id -> the shielded virtual(s) that exempt it from Dark mode,
    computed from the LIVE shield configuration every single time.

    NEVER A HARDCODED LIST. His Dark-mode shield
    (`dark_light_shield_categories`, default "Singles") is a setting he is
    still deciding about, and the whole value of exporting this is that his
    decision reaches River's morning backstop automatically rather than by
    somebody remembering to edit two repositories. It resolves through
    `dark_light._shielded_set`, which is the same function the reconcile
    itself uses — so the export cannot describe a shield the room is not
    actually keeping."""
    from spectra.services import dark_light, room_controls
    rc = room_controls.load_room_controls()
    shielded = dark_light._shielded_set(rc.dark_light_shield_categories,
                                        rc.dark_light_shield_virtuals)
    out: dict[str, list[str]] = {}
    for entry in device_entries or []:
        hit = sorted(set(entry.get("virtuals") or []) & shielded)
        if hit:
            out[str(entry.get("id") or "")] = hit
    return out


async def fixtures_export() -> dict:
    """THE MORNING BACKSTOP'S SCOPE, in one read, and it is deliberately two
    lists rather than one.

    `fixtures` is what the current/most-recent night actually took. That
    alone was not enough on 2026-09-01: he woke to lit fixtures that no run
    had ever touched, because Dark mode never clamps the shielded ones and
    nobody had told either captain that. `standing_lit_under_dark` is that
    hole, named, computed live. Turning off exactly these two lists is a
    complete morning scope; turning off only the first is the gap he already
    fell into."""
    from spectra.services import morning_read
    entries = await _device_listing()
    night = last_night() or {}
    shielded = shielded_devices(entries)
    by_id = {str(e.get("id") or ""): e for e in entries}
    return {
        "run_id": night.get("run_id"),
        "state": night.get("state"),
        "started": night.get("started"),
        "ended": night.get("ended"),
        "fixtures": list(night.get("fixtures") or []),
        "standing_lit_under_dark": [
            {**_entry_row(by_id[did]), "shielded_via": vids}
            for did, vids in sorted(shielded.items()) if did in by_id],
        "exit": dict(night.get("exit") or {}),
        # WHICH CALIBRATION THE NIGHT RAN AND WHAT CHANGED — carried here so
        # "what did last night do to my calibrations" is the SAME read as
        # "what does the morning backstop have to turn off", rather than two
        # surfaces he has to know about (spectra/services/morning_read.py).
        "calibration": dict(night.get("calibration") or {}),
        # DID SPECTRA TAKE THIS ROOM, AND HAS IT GIVEN IT BACK. On the SAME
        # read as "what do I turn off", because they are the same question
        # in the morning: a fixture still lit means something different when
        # the room was taken and handed back than when it was never taken.
        "take": _take_brief(night),
        "self_take": self_take_brief(),
        "morning_read": morning_read.build(night),
    }


#: The states in which a night is over. `active` is derived from this ONE
#: set so nothing downstream has to enumerate them a second time.
ENDED_STATES = (STATE_COMPLETE, STATE_ABORTED, STATE_ENDED_BY_MORNING,
                STATE_DECLINED, STATE_REFUSED, STATE_FAILED)


def status_brief() -> dict:
    """What `GET /api/engine/status` carries.

    THIS IS A TRIGGER, NOT A DASHBOARD FIELD (River's binding note): the
    house restores its own "Dark Music" envelope off the run's state here,
    so an ended or aborted state has to land PROMPTLY and UNAMBIGUOUSLY.

    PROMPTLY: it reads the live in-memory record, which `abort()` stamps
    synchronously BEFORE its own network work (the fixture read-backs) and
    which `_finish` stamps as soon as the room is handed back, ahead of
    building the exit report. So the state flips when the room is his again,
    not when the paperwork is done.

    UNAMBIGUOUSLY: `active` is one boolean derived from `ENDED_STATES`, so
    nothing on the house side has to enumerate our state words or guess what
    a new one means; `ended_by_morning` separates the ordinary ending from an
    interruption without changing what `active` says."""
    night = last_night()
    if not night:
        return {"state": "idle", "active": False, "run_id": None,
                "started": None, "ended": None, "ended_by_morning": False,
                "declared": declared(), "calibration": {},
                "take": _take_brief({}),
                "redarken": _redarken_brief({}),
                "self_take": self_take_brief(),
                "planned_end": planned_end_at(),
                "planned_end_label": PLANNED_END_LABEL}
    state = night.get("state")
    return {"state": state, "active": state == STATE_RUNNING,
            "run_id": night.get("run_id"),
            "started": night.get("started"), "ended": night.get("ended"),
            "ended_by_morning": state == STATE_ENDED_BY_MORNING,
            "detail": night.get("detail") or "",
            "declared": declared(),
            # WHICH CALIBRATION, ON THE POLLED SURFACE. Small and flat on
            # purpose — the whole morning read is a route of its own
            # (`GET /api/night-run/morning`), because it loads the
            # calibration and computes a diff, which is not work for a
            # surface answering every few seconds.
            "calibration": _calibration_brief(night),
            # THE TAKE AND THE GIVE-BACK, BOTH ENDS, TIMESTAMPED, SILENT —
            # the Admiral's Order 22 read for a sleeping house (the seam's
            # River addendum 8, refinement 1). These are the fields River's
            # HA sensors render into a morning he can look at; there is no
            # sound and no push anywhere on this path, because an announce
            # at 01:12 would wake him and defeat the night.
            "take": _take_brief(night),
            "redarken": _redarken_brief(night),
            "self_take": self_take_brief(),
            "planned_end": night.get("planned_end") or planned_end_at(),
            "planned_end_label": PLANNED_END_LABEL}


def _redarken_brief(night: dict) -> dict:
    """THE DARKEN AND THE RESTORE, both ends, timestamped — `_take_brief`'s
    own mirror for HOUS-319-1's redarken, on the same polled surface River's
    HA sensors read. Empty-shaped on every night that never redarkened a
    held room (an ordinary self-take, or one that ran on an already-dark
    held room)."""
    redarken = dict(night.get("redarken") or {})
    return {"redarkened": bool(redarken.get("redarkened")),
            "darkened_at": redarken.get("darkened_at") or None,
            "restored": bool(redarken.get("restored")),
            "restored_at": redarken.get("restored_at") or None,
            "why": redarken.get("why") or "",
            "verified": bool(redarken.get("verified")),
            "holding": night_held_dark.holding(),
            "detail": redarken.get("detail") or ""}


def _take_brief(night: dict) -> dict:
    """THE ANNOUNCEMENT, on the polled surface — flat, small, and both ends.

    `holding` is deliberately the DURABLE snapshot rather than this record's
    own belief: a process that crashed mid-night and has just come back has
    no in-memory record at all, and "is SPECTRA holding his room right now"
    must be answerable then above all. `taken_at`/`given_back_at` are unix
    timestamps, so the morning line River renders — "took the room 01:12,
    gave it back 02:30, released clean" — is arithmetic on his side rather
    than prose on ours."""
    take = dict(night.get("take") or {})
    return {"self_taken": bool(take.get("self_taken")),
            "taken_at": take.get("taken_at") or None,
            "given_back": bool(take.get("given_back")),
            "given_back_at": take.get("given_back_at") or None,
            "given_back_to": take.get("given_back_to") or "",
            "why": take.get("why") or "",
            "verified": bool(take.get("verified")),
            "holding": night_take.holding(),
            "detail": take.get("detail") or ""}


def _calibration_brief(night: dict) -> dict:
    """The four facts a poll should carry about last night's calibration:
    which one, which shape, how it landed, and WHETHER IT WAS APPLIED.

    `applied` is on the cheap surface deliberately. A cut-short amendment
    that measured a great deal and changed nothing looks, on every count in
    this record, exactly like a successful one — and that is the single fact
    the Admiral's ruling exists to keep visible."""
    link = dict(night.get("calibration") or {})
    if not link.get("calibration_id"):
        return {}
    return {"calibration_id": link.get("calibration_id"),
            "name": link.get("name") or "",
            "mode": link.get("mode") or "",
            "entry_id": link.get("entry_id") or "",
            "status": link.get("status") or "",
            "applied": link.get("applied", True),
            "comparable": link.get("comparable", False)}


# ── the hard planned end, and pricing a queue against it ───────────────────

def planned_end_at(now: Optional[float] = None) -> float:
    """The next `PLANNED_END_HOUR:PLANNED_END_MINUTE` in HOUSE time, as an
    epoch timestamp.

    "Next" is the whole subtlety: a night starts before midnight and runs
    past it, so the bound is tomorrow's 05:30 when the event arrives in the
    evening and TODAY's when it arrives at 02:00. Computed in the house's own
    zone so a DST boundary lands where his morning actually does rather than
    an hour out — `zoneinfo` handles the arithmetic; this must never be a
    fixed number of seconds added to a timestamp."""
    tz = ZoneInfo(HOUSE_TZ)
    local = datetime.fromtimestamp(now if now is not None else time.time(), tz)
    end = local.replace(hour=PLANNED_END_HOUR, minute=PLANNED_END_MINUTE,
                        second=0, microsecond=0)
    if end <= local:
        end = (local + timedelta(days=1)).replace(
            hour=PLANNED_END_HOUR, minute=PLANNED_END_MINUTE,
            second=0, microsecond=0)
    return end.timestamp()


def seconds_until_planned_end(now: Optional[float] = None) -> float:
    now = now if now is not None else time.time()
    return max(0.0, planned_end_at(now) - now)


async def price_items(items, *, now: Optional[float] = None) -> dict:
    """What the declared queue costs, in seconds, priced ONCE before
    anything is held.

    PRICED ONCE, AT THE TOP, deliberately: a map item's estimate comes from
    its room's own PLAN, and a plan resolved mid-run would be reading a room
    whose virtuals are currently showing the capture lamp rather than his
    show. So every item is priced before the first hold opens, and the
    per-item bound check (`fits_guard`) then spends those stored numbers
    rather than asking again.

    A MAP item is priced by the production estimator
    (`room_mapping.run_estimate_s`) against its room's real emitter count at
    this run's own settle/capture values — the same function the plan line
    he reads before pressing uses, not a second arithmetic. Its capture
    windows are the ones the RUN will use, which for an item declaring a
    manual integration time are WIDER than the ones it declared
    (`room_mapping.capture_windows`: a sensor integrating for E seconds
    gives at most 1/E fps, so the windows grow to still average
    MIN_FRAMES). Pricing the declared windows would price short against the
    one bound that must not be over-run.

    A COMMISSION item is priced at a NAMED NOMINAL
    (`commissioning.NOMINAL_PASS_S` per target per repeat) because its real
    cost depends on a pattern count this side cannot resolve without the
    stored composition. THE NOMINAL IS USED FOR THE PLANNED-END BOUND ONLY
    and never for the hold ceiling, which each run still computes for itself
    from its real plan. Said out loud rather than presented as precision it
    does not have.

    An item that CANNOT be priced (a room that no longer exists, a live read
    that fails) is priced at 0 with its reason recorded — never at a guessed
    number, and never fatally: `capture_runs` will refuse it on its own terms
    a moment later, with a better sentence than anything invented here."""
    from spectra.services import commissioning, light_field, room_mapping

    rows: list[dict] = []
    total = 0.0
    deps = None
    scope: list[str] = []
    for item in items or []:
        row = {"name": item.name, "kind": item.kind, "room_id": item.room_id,
               "seconds": 0.0, "basis": "", "note": ""}
        try:
            if item.kind == capture_runs.KIND_COMMISSION:
                targets = max(1, len(item.targets or []) or 1)
                row["seconds"] = round(
                    commissioning.NOMINAL_PASS_S * targets
                    * max(1, int(item.repeat or 1)), 1)
                row["basis"] = "nominal"
                row["note"] = ("a commissioning pass is priced at a nominal "
                               "for the planned-end bound only, never for "
                               "the hold ceiling")
            else:
                room = light_field.get_room(item.room_id)
                if room is None:
                    row["note"] = "no such room — priced at nothing"
                else:
                    if deps is None:
                        deps = room_mapping.production_deps(None)
                        scope = await room_mapping.live_virtual_ids(
                            deps.get_virtuals)
                    g, block = capture_runs.run_granularity(
                        room, item.granularity, item.block_pixels)
                    plan = await room_mapping.resolve_plan(room, deps, scope,
                                                           g, block)
                    # PRICED WITH THE WINDOWS THE RUN WILL ACTUALLY USE.
                    # A declared manual integration time holds the camera to
                    # 1/E frames a second, so `run_mapping` WIDENS both
                    # capture windows to still average MIN_FRAMES — and an
                    # item priced at its DECLARED windows would be priced
                    # short against the one bound that must not be
                    # over-run. Same function, so the two cannot drift.
                    from spectra.services import mapping_session
                    dark_c, lit_c, _refusal, _note = \
                        room_mapping.capture_windows(
                            room_mapping.clamp_capture(
                                item.dark_capture_s,
                                room_mapping.DARK_CAPTURE_S),
                            room_mapping.clamp_capture(
                                item.lit_capture_s,
                                room_mapping.LIT_CAPTURE_S),
                            item.exposure_time, mapping_session.FRAME_FPS)
                    row["seconds"] = room_mapping.run_estimate_s(
                        len(plan.emitters),
                        room_mapping.clamp_settle(item.dark_settle_s,
                                                  room_mapping.DARK_SETTLE_S),
                        dark_c,
                        room_mapping.clamp_settle(item.lit_settle_s,
                                                  room_mapping.LIT_SETTLE_S),
                        lit_c)
                    row["basis"] = f"{len(plan.emitters)} emitters"
                    if item.exposure_time:
                        row["note"] = (
                            f"priced at the WIDENED capture windows "
                            f"({dark_c:g}s dark / {lit_c:g}s lit) this "
                            f"item's integration time forces, not its "
                            f"declared ones")
        except Exception as exc:                        # noqa: BLE001
            logger.info("night run: could not price %s: %s", item.name, exc)
            row["note"] = (f"could not be priced ({type(exc).__name__}) — "
                           f"priced at nothing; the run itself will refuse "
                           f"it on its own terms if it cannot go ahead")
        total += row["seconds"]
        rows.append(row)
    now = now if now is not None else time.time()
    return {"items": rows, "total_seconds": round(total, 1),
            "window_seconds": round(seconds_until_planned_end(now), 1),
            "planned_end": planned_end_at(now),
            "planned_end_label": PLANNED_END_LABEL}


def fits_guard(price: dict, *, clock=time.time):
    """The per-item veto `capture_queue.run_queue` asks before each item.

    THE BOUND IS CHECKED PER ITEM, not once at the top, because "never
    schedule capture work past his morning" is about when each item STARTS.
    A queue that fitted at 01:00 has not necessarily got room for item six at
    05:28, and an item started then would run into the blinds opening."""
    by_name = {row["name"]: float(row.get("seconds") or 0.0)
               for row in price.get("items") or []}

    def guard(item) -> Optional[str]:
        now = clock()
        remaining = seconds_until_planned_end(now)
        need = by_name.get(item.name, 0.0)
        if need <= 0.0:
            # Unpriced: the bound cannot judge it, so it does not veto it.
            # `capture_runs` still applies every real gate, and the abort at
            # his morning still ends it with its partials kept.
            return None
        if need <= remaining:
            return None
        return mapping_refusals.night_item_will_not_fit(
            item.name, need, remaining, PLANNED_END_LABEL, 1)

    return guard


# ── THE GATE CHAIN — ONE IMPLEMENTATION, TWO CALLERS ───────────────────────
#
# `start()` and the `would-start` PREFLIGHT ask the same three questions:
# do we hold the room, is a queue declared and does it parse, and does it
# price inside the hard planned end. THEY ASK THEM THROUGH THIS ONE
# FUNCTION, on purpose and structurally.
#
# The preflight exists because his house PREPARES before it starts a night
# (River's side fires the "Dark Music" envelope), and preparing for a night
# that then declines is what lit his house up while he slept on
# 2026-09-01. So the sequencing became: ask first, prepare only on yes.
# A preflight that answered with its own copy of the gates would be worse
# than no preflight at all — it would be a confident wrong answer, the
# failure this codebase refuses everywhere else it measures anything.
#
# SO THERE IS NO SECOND IMPLEMENTATION TO DRIFT. `evaluate_start` is the
# whole chain; `start()` calls it and then acts on the answer; `would_start`
# calls it and then reports the answer. `tests/test_night_would_start.py`
# goes RED the moment either grows a gate of its own.
#
# IT IS A PURE READ. Nothing here writes a file, holds a room, drives a
# light or mutates a module global — the RECORD of a decline is written by
# `_decline`, which only `start()` calls. The one cost is the pricing read
# (a room's plan, the live virtual list), which `start()` already paid at
# exactly this point and which is the only honest way to answer the third
# question.
#
# THE STALENESS WINDOW IS NAMED, NOT CLOSED (the seam's own addendum 9): a
# yes can go stale between the preflight and the start, and closing that
# would mean reserving something, which is preparation before confirmation
# wearing a different hat. The house's safety does not depend on the yes —
# it snapshots before it prepares and restores on any non-running answer.


def _can_measure(view: dict) -> bool:
    """CAN ANYTHING MEASURE TONIGHT? — the instrument gate's predicate,
    asked of `capture_runs.session_view()` and of nothing else.

    THREE THINGS, and they are three because they can disagree (that view's
    own docstring says so, and collapsing them is how a surface starts
    lying): something is CONNECTED, its camera is HELD to a known exposure,
    and this client is allowed to SOURCE A MEASUREMENT at all — the browser's
    demotion, which is a perfectly healthy session that may aim and may not
    measure. A night declared entirely of calibration-grade items (which is
    every item kind there is today) would refuse every one of them on a
    browser, having held his room dark until his morning to do it.

    It reads the view's own fields rather than reaching into the session,
    and it asks no fourth question of its own: `capture_health`'s `impaired`
    state arrives as `unable` and is already carried by the sentence."""
    if not view.get("present") or not view.get("locked"):
        return False
    if view.get("calibration_refusal"):
        return False
    if view.get("unable"):
        # PRESENT AND UNABLE IS NOT PRESENT AND FINE (capture_health.py): a
        # connected client that has said it cannot do the job — no camera, a
        # lock it reported and did not get, a measured lever failure — is a
        # night that cannot measure, whatever its lock flag currently reads.
        return False
    return True


@dataclass
class StartGate:
    """The answer to "would a start event arriving RIGHT NOW run?", plus
    everything a real start needs so it does not resolve any of it twice."""
    ok: bool
    #: The machine word `NightRun.refusal` carries — "not_owned",
    #: "no_declared_queue", "declaration_stale", "declaration_spent",
    #: "already_running", "will_not_fit", or a calibration declaration's
    #: own kind (`night_calibration`).
    refusal: str = ""
    #: `mapping_refusals`' own sentence for that condition, verbatim.
    detail: str = ""
    #: Parsed, validated items — only on a yes.
    items: list = field(default_factory=list)
    #: What the queue was priced at. Present on a yes AND on a
    #: `will_not_fit` no, because the numbers are the reason.
    price: dict = field(default_factory=dict)
    declaration: dict = field(default_factory=dict)
    #: `night_calibration.Target` / `Resolved` when the declaration named a
    #: calibration; None when it was a plain item list.
    target: Any = None
    resolved: Any = None
    #: THE ROOM IS RELEASED AND THIS NIGHT WOULD TAKE IT (the self-taking
    #: night, `spectra/services/night_take.py`). False on every gate answer
    #: while `SPECTRA_NIGHT_SELF_TAKE` is absent — where a released room is
    #: still a plain `not_owned` decline — and false on a night that runs on
    #: a room SPECTRA already holds, which takes nothing and gives nothing
    #: back. Reported on the preflight so the house knows what a yes means.
    take_required: bool = False
    #: THE ROOM IS ALREADY HELD AND THE ENGINE IS LIVE, so this night would
    #: REDARKEN it rather than take it — `spectra/services/night_held_dark.py`
    #: (HOUS-319-1). Never both this and `take_required`: a held room is
    #: never released, and a released room taken by the self-take has not
    #: been live to begin with. False on every night that runs on an
    #: already-dark held room (nothing to redarken) or on a self-taken one.
    redarken_required: bool = False


async def evaluate_start(*, now: Optional[float] = None) -> StartGate:
    """THE THREE GATES, in the order a start applies them. A pure read.

    The order is load-bearing and unchanged from when `start()` carried it
    inline: THE BOUNDARY IS READ FIRST, before anything else is resolved or
    priced, so a declined night cannot have had a side effect — and so the
    preflight's cheapest answer is also its most important one."""
    owner = _owner()
    from fx import light_ownership
    take_required = False
    if not spectra_owns():
        # THE BOUNDARY, AND THE ONE PLACE THE ADMIRAL OVERRULED IT.
        #
        # UNARMED (the shipped state, and the state this build lands in):
        # unchanged, word for word — `mapping_refusals.night_not_owned`'s
        # own sentence, the night declined and recorded, nothing touched.
        #
        # ARMED (`SPECTRA_NIGHT_SELF_TAKE=1`, his spoken word): a RELEASED
        # room — and only a released room — may be taken by the night
        # itself, quietly, and is given back on every way out. A room held
        # by the older SpotFX process or mid-handover still declines here:
        # displacing a live writer while he sleeps is not what he asked
        # for, and `released` is the one owner state that means nobody is
        # writing — which is also the state the exit restores.
        #
        # THE TAKE ITSELF HAPPENS IN `start()`, NEVER HERE. This function
        # is a pure read that both callers share, and a preflight that
        # took a room would be the worst thing in this file.
        if not (night_take.armed() and owner == light_ownership.RELEASED):
            return StartGate(False, "not_owned",
                             mapping_refusals.night_not_owned(owner))
        take_required = True
    # THE OTHER HALF OF THE SAME BOUNDARY (HOUS-319-1): SPECTRA already
    # holds this room — the ordinary way, no self-take involved — and if
    # the engine is LIVE on it, a night here would refuse at
    # `calibration_runs._engine_live()` every time, regardless of music.
    # This never takes the room (it is already SPECTRA's) and never
    # releases it (it stays SPECTRA's throughout and after) — it only
    # decides whether the darken happens in `start()`. False when the
    # engine is already dark (a self-taken night reaching this branch
    # never does — it took the EARLY return above — and nothing else
    # leaves a held room's engine dark outside a night), so a redarken is
    # never attempted on a room with nothing to redarken.
    redarken_required = False
    if not take_required and spectra_owns():
        from spectra.services import engine as engine_mod
        redarken_required = engine_mod.is_live_now()
    if running():
        return StartGate(False, "already_running",
                         mapping_refusals.night_already_running(
                             current.id if current else "?"))
    if capture_queue.running():
        # Not this seam's queue — somebody started one from the page or the
        # command line. It holds the same room and the same camera, so a
        # night started over the top of it would be two runs fighting; and
        # stopping HIS queue to run ours would be helping ourselves to more
        # than the room.
        return StartGate(False, "already_running",
                         mapping_refusals.NIGHT_FOREIGN_QUEUE_RUNNING)
    declaration = load_declaration()
    if declaration is None:
        return StartGate(False, "no_declared_queue",
                         mapping_refusals.NO_DECLARED_NIGHT_QUEUE)

    # STALE OR SPENT, RIGHT HERE — before the instrument gate, before
    # calibration resolution, before anything is priced (HOUS-292-1). "A
    # queue is declared" is the cheapest fact this gate chain can ask, and
    # it is the one House asked this check to sit beside: a camera-missing
    # host must answer `declaration_stale` for an order that has outlived
    # its window EVEN THOUGH it would also fail the instrument gate a few
    # lines down, because staleness is a fact about the ORDER and the
    # instrument gate is a fact about tonight's camera — conflating them
    # would have a fixed camera make a stale order look newly viable.
    window = declaration_window(declaration, now=now)
    if window["stale"]:
        return StartGate(False, "declaration_stale",
                         mapping_refusals.night_declaration_stale(
                             declaration.get("label") or "",
                             _house_dt_label(window["window_end"])),
                         declaration=dict(declaration))
    if window["spent"]:
        return StartGate(False, "declaration_spent",
                         mapping_refusals.night_declaration_spent(
                             declaration.get("label") or ""),
                         declaration=dict(declaration))

    # A CALIBRATION, OR A PLAIN LIST. Resolved through
    # `night_calibration`, which reaches the calibration's own declaration
    # and `amendment.resolve_subset` — the same functions the /run and
    # /amend routes use — and then `capture_queue.parse_items`, the one
    # validator. A calibration deleted between his declaring it and his
    # falling asleep declines by name here, before anything is priced.
    target = night_calibration.parse_target(declaration)
    resolved = None
    if target.declared or target.refusal:
        resolved = night_calibration.resolve(target)
        if resolved.refusal:
            return StartGate(False, resolved.refusal_kind, resolved.refusal,
                             declaration=dict(declaration))
        items = capture_queue.parse_items(resolved.items)
    else:
        try:
            items = capture_queue.parse_items(declaration["items"])
        except ValueError as exc:
            # A declaration that parsed when he wrote it and does not now (a
            # hand-edited file, a renamed field) is still a decline with a
            # sentence, never a 3am traceback.
            return StartGate(False, "no_declared_queue",
                             f"{mapping_refusals.NO_DECLARED_NIGHT_QUEUE} "
                             f"(the stored declaration no longer parses: "
                             f"{exc})",
                             declaration=dict(declaration))

    # THE INSTRUMENT GATE — a room must never be TAKEN for a night that
    # cannot measure (the seam's addendum 10, item 1), and by the same
    # argument a room must never be HELD DARK all night for one either.
    # So it applies to every night, self-taking or not.
    #
    # WHERE IT SITS IS DELIBERATE. After the ownership boundary, so an
    # unarmed released room still answers `not_owned` with its own sentence
    # and this gate can never change what that night says. After the
    # declaration, because "no queue declared" is the cheaper and more
    # actionable answer when both are true. Before pricing, because pricing
    # resolves rooms and plans and there is no reason to spend that on a
    # night that has nothing to look through.
    #
    # `capture_runs.session_view()` is the ONE thing asked about the camera
    # (this module's own docstring: nothing here knows where the camera is),
    # and the sentence is the session's own — see `night_no_instrument`.
    try:
        view = capture_runs.session_view()
    except Exception as exc:                            # noqa: BLE001
        # A REPORTING SURFACE MUST NEVER 500 A 1AM PUSH. Home Assistant
        # fires and forgets, so a traceback out of this gate is a night
        # nobody can explain in the morning. An unreadable view is treated
        # as "we cannot say anything can measure", which is the same answer
        # as no camera and lands as an ordinary recorded decline.
        logger.exception("night run: could not read the capture session")
        view = {"present": False,
                "refusal": f"the camera session could not be read "
                           f"({type(exc).__name__}: {exc})."}
    if not _can_measure(view):
        return StartGate(False, "no_instrument",
                         mapping_refusals.night_no_instrument(view),
                         declaration=dict(declaration),
                         take_required=take_required,
                         redarken_required=redarken_required)

    # PRICED BEFORE ANYTHING IS HELD, against the hard planned end. A queue
    # that cannot finish before his morning routine (and the blinds opening
    # just after it) does not start: daylight in the frame is a contaminant,
    # so this is a bound, not a preference.
    price = await price_items(items, now=now)
    if price["total_seconds"] > price["window_seconds"]:
        return StartGate(False, "will_not_fit",
                         mapping_refusals.night_will_not_fit(
                             price["total_seconds"], price["window_seconds"],
                             PLANNED_END_LABEL),
                         price=price, declaration=dict(declaration),
                         take_required=take_required,
                         redarken_required=redarken_required)
    return StartGate(True, items=items, price=price,
                     declaration=dict(declaration), target=target,
                     resolved=resolved, take_required=take_required,
                     redarken_required=redarken_required)


async def would_start() -> dict:
    """THE PREFLIGHT — would a start event arriving right now run?

    A PURE READ answering the exact gates the real start applies, computed
    by the exact function the real start calls. No auth (a read cannot start
    anything), no writes, no state: calling it a hundred times leaves every
    store byte-identical.

    It also carries the planned end and, when a queue is declared, what that
    queue priced at — both already computed by the gate chain, and both
    things River's side may want to show."""
    gate = await evaluate_start()
    # `declared` is a REPORT FIELD, not a gate — it is the same cheap signal
    # `status_brief()` already publishes (is there a declaration on disk at
    # all), so the two reads River's side may poll cannot say different
    # things about the same file. Whether that declaration would actually
    # RUN is `would_start`, which is the gate chain's answer and nothing
    # else's.
    out: dict = {"would_start": gate.ok,
                 "planned_end": planned_end_at(),
                 "planned_end_label": PLANNED_END_LABEL,
                 "declared": declared(),
                 "self_take": self_take_brief()}
    if gate.price:
        out["priced_seconds"] = gate.price.get("total_seconds")
        out["window_seconds"] = gate.price.get("window_seconds")
    if gate.ok:
        out["label"] = str(gate.declaration.get("label") or "")
        out["items"] = len(gate.items)
        # WHAT A YES MEANS FOR HIS ROOM. `true` says this start would TAKE a
        # released room itself and give it back on every way out (the
        # self-taking night); `false` is the original meaning — SPECTRA
        # already holds the lights and the night changes nothing about
        # whose they are. River's side shows it; nothing branches on it,
        # because `would_start` is still the whole answer.
        out["will_take_room"] = gate.take_required
        # WHAT A YES MEANS FOR A ROOM SPECTRA ALREADY HOLDS, LIVE
        # (HOUS-319-1). `true` says this start would put the show on paper
        # for the capture and resume the house's current mode on the way
        # out — never a take, never a release. `false` covers both an
        # already-dark held room (nothing to redarken) and a self-taken
        # one. Home Assistant does not read this field; it is published for
        # the same reason `will_take_room` is — a read that does not have
        # to guess at an env var or an engine state over his shoulder.
        out["will_redarken_room"] = gate.redarken_required
        return out
    # THE SENTENCE THE START ITSELF WOULD GIVE, not a preflight rewording of
    # it — it comes back from the one gate chain, so there is nothing here
    # that could describe his night differently from the record.
    out["reason"] = gate.detail
    out["code"] = gate.refusal
    return out


def self_take_brief() -> dict:
    """WHETHER THE SELF-TAKING NIGHT IS ARMED ON THIS DEPLOY, published so a
    `not_owned` decline is legible without anyone reading an env var over
    his shoulder: unarmed, that decline is the DESIGNED outcome; armed, it
    means the room was held by something other than nobody."""
    return {"armed": night_take.armed(), "holding": night_take.holding()}


# ── starting ───────────────────────────────────────────────────────────────

def _window_record(window, closed: Optional[dict] = None) -> dict:
    """The window's two ends on ONE record, without either overwriting the
    other — `night_take.merge_announcement`'s own lesson, which was learned
    by writing that merge wrong twice. The open says what came up; the close
    says whether River was told to put his house back, and at breakfast both
    are worth reading."""
    record = window.as_dict() if hasattr(window, "as_dict") \
        else dict(window or {})
    if closed:
        record["close"] = dict(closed)
    return record


def _decline(trigger: dict, refusal: str, detail: str,
             price: Optional[dict] = None,
             take: Optional[dict] = None,
             redarken: Optional[dict] = None,
             window: Optional[dict] = None,
             declaration: Optional[dict] = None) -> NightRun:
    run = NightRun(id=uuid.uuid4().hex[:12], state=STATE_DECLINED,
                   trigger=dict(trigger), started=time.time(),
                   ended=time.time(), detail=detail, refusal=refusal,
                   price=dict(price or {}), planned_end=planned_end_at(),
                   # A TAKE THAT REFUSED IS ON THE RECORD TOO — a night that
                   # tried to take the room and could not is a different
                   # fact from one that never tried, and at breakfast it is
                   # the more interesting of the two.
                   take=dict(take or {}),
                   # AND A REDARKEN THAT REFUSED, on the same reasoning —
                   # HOUS-319-1: a night that tried to put a held room's
                   # show on paper and could not is worth reading at
                   # breakfast too.
                   redarken=dict(redarken or {}),
                   # AND THE WINDOW, on the same reasoning: a night that
                   # asked River for the mains and then declined because
                   # they never came up is a completely different morning
                   # from one that declined before asking her anything.
                   window=dict(window or {}))
    save_night(run)
    # NOTHING IS GATED BY A NIGHT THAT NEVER STARTED. Every return from
    # `start()` after the token is minted comes through here, so this is the
    # one place a declined night's token is released — House's watch-item 1,
    # that a stop from an earlier run must not refuse a later one. (A
    # decline that happens before any token is minted clears nothing: `end`
    # is a no-op with none installed; and a decline raised WHILE A NIGHT IS
    # RUNNING — his house re-firing `start`, which declines
    # `already_running` — releases nothing at all. See
    # `_release_stop_token`.)
    _release_stop_token()
    logger.warning("night run: DECLINED (%s) — %s", refusal, detail)
    # THE DECLARATION'S OWN SPEND (HOUS-292-1). Inside the one window it
    # covers, a declared order is spent once a night declines for a reason
    # other than `not_owned` or `no_instrument` — neither of which is a
    # fact about the ORDER, so a later try in the same window must still be
    # able to run it. `declaration_stale`/`declaration_spent` are excluded
    # too: marking either spent again would be a no-op on a record that is
    # already closed out. A decline with no declaration to mark (the
    # ownership and already-running gates, which return before one is even
    # loaded) is a no-op here for the same reason `_mark_spent` has nothing
    # to write.
    if declaration and refusal not in SPEND_EXEMPT_REFUSALS \
            and refusal not in _STALENESS_REFUSALS:
        _mark_spent(run.id, refusal)
    return run


async def start(trigger: dict) -> NightRun:
    """A sleep-window start event. Returns the night's record either way —
    a decline is a record, not an exception, because that is what makes the
    boundary safe to leave armed.

    EVERY GATE IT APPLIES IS `evaluate_start`'s, and there is no second copy
    of one here: the `would-start` preflight the house asks BEFORE it
    prepares its envelope calls the same function, so the two can never
    disagree except by time passing between them. See that function's own
    section comment for why that is structural rather than a convention.

    THE GATE IS ASKED HERE AND THE ROOM IS TAKEN NEXT DOOR, and the split is
    one line of safety rather than a second idea (HOUS-372-12 / House's
    watch-item 1). `_take_and_run` mints the night's STOP TOKEN before the
    first thing that can take time, and `_decline`/`_finish` release it on
    every ordinary way out — but those are the ordinary ways out, and the
    functions in between are only DESIGNED never to raise. "Designed never
    to" is not "cannot", and the cost of being wrong is that a stop arriving
    afterwards would refuse every LATER run in the process. So the one
    escape those two cannot see is caught here.

    THE GATE STAYS IN THIS FUNCTION'S OWN BODY on purpose:
    `tests/test_night_would_start.py` reads it out of the source and proves
    that this caller and the preflight share ONE gate chain, and a split
    that moved `evaluate_start()` out of sight would have moved that proof's
    subject out of sight with it. That test reads `_take_and_run` too."""
    global current, _task

    gate = await evaluate_start()
    if not gate.ok:
        # A DECLINE IS A RECORD. `_decline` is the only thing on this path
        # that writes anything, which is exactly what keeps the preflight a
        # pure read while sharing every gate with this one.
        return _decline(trigger, gate.refusal, gate.detail, price=gate.price,
                        declaration=gate.declaration)
    try:
        return await _take_and_run(trigger, gate)
    except BaseException:
        _release_stop_token()
        raise


async def _take_and_run(trigger: dict, gate: "StartGate") -> NightRun:
    """`start`'s second half, once its one gate has said yes: take the room
    (or redarken it), record the night, and hand it to `_work`.

    NOT A SECOND START AND NOT A SECOND GATE — read `start`'s docstring,
    which is this function's too. It is a separate function only so that a
    throw anywhere in here cannot leave the night's stop token installed;
    every gate it could grow is the one `start` already asked, and
    `tests/test_night_would_start.py` holds it to that by name."""
    global current, _task

    declaration, items = gate.declaration, gate.items
    price, target, resolved = gate.price, gate.target, gate.resolved

    # THE QUIET TAKE, and it is the LAST thing before the run — every gate
    # above has already passed, including the instrument gate, so a room is
    # never taken for a night that could not have run anyway.
    #
    # A TAKE THAT REFUSES IS A DECLINED NIGHT, not a half-held room:
    # `take_room` never raises and `run_handover` lands single-owner on
    # every failure path, so the worst case here is exactly the status quo
    # — the room released, nothing lit, the night on the record with a
    # sentence. `spectra/services/night_take.py` is the binding statement.
    #
    # THE RUN ID IS MINTED FIRST AND USED FOR BOTH — the pre-take snapshot
    # names the night it took the room for, and the cold start's own
    # recovery looks the night up BY THAT ID. Two ids here would leave a
    # crashed night's record stuck at "running" forever with a snapshot
    # pointing at a night nobody recorded.
    run_id = uuid.uuid4().hex[:12]
    take = night_take.TakeResult()
    redarken = night_held_dark.RedarkenResult()
    # READ BEFORE THE WINDOW, not just before the take. The fixture wait
    # below can spend real seconds, and a stop arriving inside it has no
    # night to stop yet — so the mark has to be taken ahead of the FIRST
    # thing that can take time, or the wait would silently swallow it.
    stop_mark = _stop_mark
    # AND THE NIGHT'S OWN STOP TOKEN, minted at the same moment and for the
    # same reason one line up — before the FIRST thing that can take time,
    # so there is no second of this start a stop can land in unheard. It is
    # what carries a stop across the stages once the run is going
    # (`spectra/services/run_stop.py`); every way out of this function
    # before the run starts goes through `_decline`, which ends it.
    run_stop.begin()
    # ── HOW MUCH OF HIS HOUSE THIS NIGHT MAY TOUCH ────────────────────────
    # The declared items name rooms, and a room names carriers, and a
    # carrier names fixtures — so a night that maps the living room has no
    # business bringing up the Hue entertainment groups that span the
    # hallway, the bedroom and the bathroom. Resolved from the DECLARATION,
    # before anything is taken; unresolvable widens back to the whole room
    # WITH A REASON rather than guessing narrow (`spectra/services/
    # take_scope.py` is the binding statement).
    #
    # RESOLVED HERE RATHER THAN INSIDE THE TAKE, because the WINDOW below
    # needs the same answer: the fixtures waited for must be exactly the
    # fixtures brought up, and a night that does not need a take still
    # needs its sconces powered. One resolution, two consumers.
    scope = take_scope.resolve_for_items(items)
    logger.warning("night run: take scope — %s", scope.reason)

    # ── THE WINDOW, BEFORE ANYTHING ELSE ──────────────────────────────────
    # River powers the sconce mains and holds his away automations off this
    # one event, and SPECTRA then WAITS for the run's own fixtures to
    # answer. A 200 from her is not a lit sconce, so the gate is the
    # measurement: a room taken with a dark sconce measures the dark for
    # four hours and calls the result a map.
    #
    # IT RUNS WHETHER OR NOT A TAKE IS NEEDED. The mains is about POWER,
    # not about ownership — a night on a room SPECTRA already holds needs
    # its sconces lit exactly as much as one that takes it.
    #
    # INERT with no River configured: nothing sent, nothing waited for,
    # nothing gated, no marker written. `spectra/services/night_window.py`
    # is the binding statement.
    window = await night_window.open_for_run(run_id, scope=scope)
    if not window.ok:
        # DO NOT TAKE, AND DO NOT LEAVE ANYTHING HELD. The window we just
        # opened is closed again immediately, so his away automations are
        # not held for a night that is not going to happen.
        closed = await night_window.close_for_run(
            why=night_window.WHY_SCONCES_DARK, run_id=run_id)
        return _decline(trigger, night_window.REFUSAL_SCONCES_DARK,
                        mapping_refusals.night_sconces_did_not_come_up(
                            window.fixtures, window.ping.detail),
                        price=gate.price,
                        window=_window_record(window, closed),
                        declaration=declaration)
    if _stop_mark > stop_mark:
        # HE GOT UP WHILE WE WERE WAITING FOR HIS SCONCES. Nothing has been
        # taken, so this costs him nothing but the window — which goes
        # straight back, because a stop is a stop whichever second of the
        # start it lands in.
        closed = await night_window.close_for_run(
            why=night_window.WHY_ABORTED, run_id=run_id)
        detail = (mapping_refusals.night_stopped_during_the_redarken(
                      _stop_source)
                  if gate.redarken_required else
                  mapping_refusals.night_stopped_during_the_take(
                      _stop_source))
        logger.warning("night run: STOPPED WHILE THE WINDOW WAS OPENING — "
                       "nothing was taken")
        return _decline(trigger, "stopped_during_take", detail,
                        price=gate.price,
                        window=_window_record(window, closed),
                        declaration=declaration)

    if gate.take_required:
        take = await night_take.take_room(run_id, scope=scope)
        if not take.took:
            # THE WINDOW IS OURS TO CLOSE ON EVERY WAY OUT, including the
            # ones the take itself refuses on: a night that never happened
            # must not leave his away automations held.
            closed = await night_window.close_for_run(
                why=night_window.WHY_ABORTED, run_id=run_id)
            return _decline(trigger, take.refusal, take.detail,
                            price=gate.price, take=take.as_dict(),
                            window=_window_record(window, closed),
                            declaration=declaration)
        if _stop_mark > stop_mark:
            # HE GOT UP WHILE WE WERE TAKING IT. The stop arrived with no
            # night to stop and `capture_queue.stop()` had nothing to say
            # no to, so this is the only place it can be honoured — and it
            # must be, because a touched house is his house and the room is
            # now held. Straight back, and recorded as the stopped night it
            # is rather than as a night that never happened.
            back = await night_take.give_back(why=night_take.WHY_ABORTED,
                                              run_id=run_id)
            # AFTER THE ROOM HAS GONE BACK, never before — she restores his
            # baseline into a room SPECTRA has already let go of.
            closed = await night_window.close_for_run(
                why=night_window.WHY_ABORTED, run_id=run_id)
            detail = mapping_refusals.night_stopped_during_the_take(
                _stop_source)
            logger.warning("night run: STOPPED DURING THE TAKE — the room "
                           "went straight back")
            return _decline(trigger, "stopped_during_take", detail,
                            price=gate.price,
                            take=night_take.merge_announcement(
                                take.as_dict(), back.as_dict()),
                            window=_window_record(window, closed),
                            declaration=declaration)

    if gate.redarken_required:
        # THE QUIET REDARKEN (HOUS-319-1): the room is already SPECTRA's —
        # no take, no handover, no ownership write anywhere on this path —
        # and the engine is live on it, so the night puts the show on
        # paper before anything measures. Last thing before the run, same
        # reasoning as the take above: every gate has already passed.
        redarken = await night_held_dark.darken(run_id, scope=scope)
        if not redarken.darkened:
            # THE WINDOW IS OURS TO CLOSE ON EVERY WAY OUT, including this
            # one — a night that never happened must not leave his away
            # automations held.
            closed = await night_window.close_for_run(
                why=night_window.WHY_ABORTED, run_id=run_id)
            return _decline(trigger, redarken.refusal, redarken.detail,
                            price=gate.price, redarken=redarken.as_dict(),
                            window=_window_record(window, closed),
                            declaration=declaration)
        if _stop_mark > stop_mark:
            # HE GOT UP WHILE WE WERE DARKENING IT. There is no ownership
            # to hand back, but the show was just put on paper over a room
            # he is now standing in — straight back to live, recorded as
            # the stopped night it is.
            restored = await night_held_dark.restore(
                why=night_held_dark.WHY_ABORTED, run_id=run_id)
            # NO `NightRun` IS EVER CREATED ON THIS PATH — it declines
            # before line ~1569's `NightRun(...)` below even runs — so
            # `_finish()`'s/`abort()`'s own terminal-stamp hooks never fire
            # to close this redarken's window (HOUS-319-10 item 1). This is
            # the one call site that must close it directly.
            night_held_dark.mark_night_terminal(run_id)
            closed = await night_window.close_for_run(
                why=night_window.WHY_ABORTED, run_id=run_id)
            detail = mapping_refusals.night_stopped_during_the_redarken(
                _stop_source)
            logger.warning("night run: STOPPED DURING THE REDARKEN — the "
                           "room went straight back to its live show")
            return _decline(trigger, "stopped_during_take", detail,
                            price=gate.price,
                            redarken=night_held_dark.merge_announcement(
                                redarken.as_dict(), restored.as_dict()),
                            window=_window_record(window, closed),
                            declaration=declaration)

    entries = await _device_listing()
    run = NightRun(id=run_id, state=STATE_RUNNING,
                   trigger=dict(trigger), started=time.time(),
                   label=str(declaration.get("label") or ""),
                   fixtures=run_fixture_rows(items, entries),
                   price=price, planned_end=price["planned_end"],
                   calibration=(night_calibration.record(target, resolved)
                                if resolved is not None else {}),
                   take=take.as_dict() if take.took else {},
                   redarken=redarken.as_dict() if redarken.darkened else {},
                   window=window.as_dict())
    current = run
    save_night(run)
    # THE DECLARATION IS SPENT THE MOMENT A NIGHT RUNS ON IT (HOUS-292-1) —
    # before the queue itself starts, because "ran" is this run existing,
    # not it finishing: a night that crashes mid-queue still had its try.
    _mark_spent(run.id, "started")
    logger.warning("night run %s: starting %d declared item(s) over %d "
                   "fixture(s), priced at %.0fs of a %.0fs window to %s",
                   run.id, len(items), len(run.fixtures),
                   price["total_seconds"], price["window_seconds"],
                   PLANNED_END_LABEL)
    _task = asyncio.create_task(_work(run, items, target, resolved),
                                name="spectra-night-run")
    return run


async def _live_devices() -> list:
    """The LIVE driver objects — the only thing that can be asked a firmware
    state, exactly as `room_mapping.production_deps.fixture_devices` reads
    them."""
    from spectra.services.live_host import live
    host = getattr(live, "host", None)
    if host is None:
        return []
    return list(host.devices.values())


async def _brightness_request(devices) -> dict:
    """Read each run fixture's master brightness and, where it is below
    full, RECORD a request for him to raise it in Home Assistant — never a
    write (the Admiral's D1a, 2026-10-12). Never raises: a night does not
    stop over a reading."""
    from spectra.services import fixture_brightness
    try:
        readings = await fixture_brightness.read_all(devices)
    except Exception:                                   # noqa: BLE001
        logger.exception("night run: reading fixture brightness failed")
        return {}
    return {"readings": [r.as_dict() for r in readings],
            "request": fixture_brightness.raise_request(readings)}


async def _work(run: NightRun, items, target=None, resolved=None) -> None:
    """The night itself. Never raises past here: an unattended caller gets a
    record, and the record says what happened.

    ONE WALK, TWO CALLERS INTO IT. A plain declaration goes straight to
    `capture_queue.run_queue`; a CALIBRATION declaration goes to
    `calibration_runs` (through `night_calibration.execute`), which runs the
    same `run_queue` with the same `guard` and the same `save` and then
    appends one entry to that calibration's lineage. The power context, the
    planned-end guard, the record-after-every-item and the honest exit are
    outside the branch on purpose: nothing about a night changes because of
    what it was declared to run."""
    global current
    run_ids = {str(f.get("id")) for f in run.fixtures}
    # Held outside the try so the record carries what `owned()` did on EVERY
    # path — including the failing one, where the restores that land in its
    # own `finally` are exactly what a reader needs to know about.
    held: list = []
    try:
        devices = await _live_devices()
        mine = [d for d in devices
                if str(getattr(d, "id", "") or "") in run_ids]
        from spectra.services import night_power
        async with night_power.owned(mine) as power:
            held.append(power)
            run.power = power.as_dict()
            run.brightness = await _brightness_request(mine)
            save_night(run)
            # NEVER SCHEDULE PAST HIS MORNING. Checked before EVERY item,
            # not once at the top: a queue that fitted at 01:00 has not
            # necessarily got room for item six at 05:28. The SAME guard
            # goes down either branch — a calibration's declared queue is
            # priced and bounded exactly as a plain one is.
            guard = fits_guard(run.price)
            persist = _queue_persist(run)
            if resolved is not None:
                await _run_calibration(run, target, resolved, guard, persist)
            else:
                queue_run = capture_queue.new_run(list(items),
                                                  label=run.label)
                await capture_queue.run_queue(
                    list(items), label=run.label, run=queue_run,
                    save=persist, guard=guard)
                run.queue = queue_run.as_dict()
    except Exception as exc:                            # noqa: BLE001
        logger.exception("night run %s: failed", run.id)
        run.state = STATE_FAILED
        run.detail = (f"The night run stopped on an unexpected error "
                      f"({type(exc).__name__}: {exc}). Anything measured "
                      f"before that is kept in its own store.")
    finally:
        # Read AFTER the context has exited, on every path: the restores
        # only land in `owned()`'s own finally, and a record that stopped at
        # the pre-restore snapshot would understate what happened to his
        # fixtures on exactly the night it mattered most.
        if held:
            run.power = held[0].as_dict()
        await _finish(run)


async def _run_calibration(run: NightRun, target, resolved, guard,
                           persist) -> None:
    """RUN THE DECLARED CALIBRATION and land its verdict on this night.

    THE RUN IS `calibration_runs`' OWN, unchanged: every gate a pressed run
    applies applies here, because there is no second path to skip one on.
    What this adds is the night's two seams — the planned-end `guard` and
    the record-after-every-item `save` — and the translation of the entry's
    outcome into the night's own state.

    A REFUSAL IS `STATE_REFUSED`, NOT A FAILURE AND NOT A DECLINE. The seam
    worked, the boundary held, the room was held and handed back, and the
    calibration's own gate said no — most often an amendment whose mixing
    gate would not vouch for the result. That is a read in the morning, and
    it is never quietly widened into a full re-take he did not declare.

    EXCEPT WHEN THE REFUSAL IS THIS RUN'S OWN STOP (`entry.refusal ==
    "stopped"`): that is `abort()`'s outcome to name, not this function's,
    and `abort()` is very possibly still mid-flight — it has several real
    awaits ahead of its own terminal stamp, while this function can get
    back here with none. Stamping `STATE_REFUSED` first would win that race
    and read as a refused calibration rather than as his morning routine or
    an abort. So this leaves `run.state` at `STATE_RUNNING`, same as the
    plain declared-item path already does when its queue stops mid-queue:
    `abort()` or `_finish()` resolves it, whichever reaches it first."""
    cal, entry = await night_calibration.execute(
        target, resolved, guard=guard, save=persist,
        label=run.label or resolved.calibration.name)
    run.calibration = night_calibration.record(target, resolved, entry)
    if run.state != STATE_RUNNING:
        # HIS MORNING (or a touched light) ALREADY ENDED THIS NIGHT while
        # the run was in flight — `abort()` stamps the state and the
        # sentence synchronously, ahead of its own network work, because the
        # house restores its envelope off them. Overwriting either here
        # would replace "this ended at his morning routine" with "this ran
        # and came back partial", which is the same night described as an
        # ordinary one. The calibration link above is still recorded: WHAT
        # it measured is this function's to say, WHY it stopped is not.
        save_night(run)
        return
    if entry.status == capture_runs.STATUS_REFUSED and entry.refusal == "stopped":
        save_night(run)
        return
    if entry.status == capture_runs.STATUS_REFUSED:
        run.state = STATE_REFUSED
        run.refusal = entry.refusal or "calibration"
        run.detail = mapping_refusals.night_calibration_refused(
            cal.name, target.word, entry.detail)
        logger.warning("night run %s: %s '%s' refused — %s", run.id,
                       target.word, cal.name, entry.detail)
    else:
        run.detail = mapping_refusals.night_calibration_ran(
            cal.name, target.word, entry.detail)
    save_night(run)


def _queue_persist(run: NightRun):
    """The queue writes its own record after every item; this piggybacks the
    night's record onto the same moment, so both files agree at every
    boundary rather than the night's being a stale copy until the end."""
    def persist(queue_run) -> dict:
        body = capture_queue.save_queue(queue_run)
        run.queue = queue_run.as_dict()
        save_night(run)
        return body
    return persist


@dataclass
class Instruments:
    """The live handles the honest exit needs, captured BEFORE the room is
    given back.

    Releasing tears the live stack down (`release.py`: `live.host` goes to
    None, every driver is deactivated), so a self-taken night that released
    first and read the fixtures afterwards would report UNKNOWN for every
    one of them — an exit report that says nothing, on exactly the night
    nobody was awake for. The DRIVER OBJECTS themselves keep working after a
    teardown: a WLED read is plain HTTP to the fixture and a Hue read is
    plain REST to the bridge, neither of which cares whether a render thread
    is running. So the handles are taken while the stack is up and the reads
    happen after the give-back — which also makes the report answer a
    strictly better question than it used to: not "was the room dark while
    we held it" but "is it dark now that we have let go"."""
    entries: list = field(default_factory=list)
    devices_by_id: dict = field(default_factory=dict)
    host: Any = None


async def capture_instruments(run: NightRun) -> "Instruments":
    """Take the live handles now, for a read that happens later. Never
    raises: an exit report with nothing to read is still better than a night
    that failed to hand the room back because a device listing timed out."""
    try:
        entries = await _device_listing()
    except Exception:                                   # noqa: BLE001
        logger.exception("night run %s: could not list devices before the "
                         "give-back", run.id)
        entries = []
    try:
        devices = {str(getattr(d, "id", "") or ""): d
                   for d in await _live_devices()}
    except Exception:                                   # noqa: BLE001
        logger.exception("night run %s: could not read the live devices "
                         "before the give-back", run.id)
        devices = {}
    from spectra.services.live_host import live
    return Instruments(entries=entries, devices_by_id=devices,
                       host=getattr(live, "host", None))


async def give_room_back(run: NightRun, why: str) -> dict:
    """GIVE THE ROOM BACK IF THIS NIGHT TOOK IT — the one call every exit
    path makes, idempotent, gated on `night_take`'s own durable snapshot and
    never on this record.

    IT COSTS A NIGHT THAT TOOK NOTHING EXACTLY NOTHING — the holding check
    is a file stat, and every step after it (including capturing the
    instruments, which is a real device read) happens only on the far side
    of it. A night on a room SPECTRA already held is byte-identical to
    before this seam existed, right down to `build_exit` reading the live
    stack itself.

    On the far side it captures the instruments first (see `Instruments`
    for why) and lands the give-back on the record, so the announcement is
    durable before anything else about the exit is written."""
    if not night_take.holding():
        return {}
    if run.instruments is None:
        run.instruments = await capture_instruments(run)
    result = await night_take.give_back(why=why, run_id=run.id)
    if result.given_back or result.announce:
        # ONE MERGE, and it is `night_take`'s — see `merge_announcement` for
        # why folding a give-back in naively drops the take's own end of the
        # announcement.
        run.take = night_take.merge_announcement(run.take, result.as_dict())
    return result.as_dict()


async def restore_held_room(run: NightRun, why: str) -> dict:
    """PUT A REDARKENED HELD ROOM BACK ON ITS LIVE SHOW IF THIS NIGHT
    DARKENED IT — HOUS-319-1's own half of `give_room_back`, idempotent,
    gated on `night_held_dark`'s own durable snapshot and never on this
    record.

    IT COSTS A NIGHT THAT NEVER REDARKENED EXACTLY NOTHING — same reason
    `give_room_back` costs a night that never took anything nothing: the
    holding check is a file stat.

    UNLIKE `give_room_back`, this never captures the live instruments
    first: a redarken never tears the stack down to a `None` host (nothing
    is released), and `restore()` itself leaves a freshly-reactivated live
    stack standing, which is exactly what the exit report should read —
    the room as it is now, driving the house's current mode, not a stale
    handle to the paper show that just ended."""
    if not night_held_dark.holding():
        return {}
    result = await night_held_dark.restore(why=why, run_id=run.id)
    if result.restored or result.announce:
        run.redarken = night_held_dark.merge_announcement(
            run.redarken, result.as_dict())
    return result.as_dict()


async def close_night_window(run: NightRun, why: str) -> dict:
    """CLOSE THE WINDOW IF THIS NIGHT OPENED ONE — the one call every exit
    path makes, idempotent, gated on `night_window`'s own durable marker and
    never on this record.

    It lands on the record so "was his house put back" is a read at
    breakfast rather than an inference, and it merges rather than replaces
    for `night_take.merge_announcement`'s own reason: the open says which
    fixtures came up, and losing that to record the close would throw away
    the more interesting half."""
    closed = await night_window.close_for_run(why=why, run_id=run.id)
    if closed:
        run.window = _window_record(run.window, closed)
    return closed


async def _finish(run: NightRun) -> None:
    """Close the night out: hand the room back, read every fixture BACK AT
    THE LIGHT, and write the record. Runs on the normal path and the abort
    path alike — an exit report only produced when things went well would be
    exactly the report nobody needs.

    THE ORDER IS THE SEMANTICS, and it is the same order `abort` keeps: the
    hold is closed, the instruments are captured, THE ROOM IS GIVEN BACK,
    THE WINDOW IS CLOSED (so River restores his bedtime baseline into a room
    SPECTRA has already let go of, never one it is still holding), the
    terminal state is stamped and SAVED (River's own re-dark trigger rides
    that state, so it must land before the paperwork), the give-back is
    announced, and only then are the fixtures read back at the light. The
    room is his again before he is told it is."""
    from spectra.services import flare_preview_hold
    try:
        await flare_preview_hold.close_hold()
    except Exception:                                   # noqa: BLE001
        logger.exception("night run %s: the final hold close failed", run.id)
    # THE ROOM FIRST. A no-op — and a free one — on every night that did
    # not take it.
    await give_room_back(run, night_take.WHY_FINISHED)
    # AND A REDARKENED HELD ROOM, same order, same reasoning — HOUS-319-1.
    # Mutually exclusive with the give-back above in practice (a night
    # either took a released room or redarkened a held one, never both),
    # and a free no-op on every night that did neither.
    await restore_held_room(run, night_held_dark.WHY_FINISHED)
    # THEN THE WINDOW, and the order is the semantics exactly as it is
    # above: River restores his bedtime baseline into a room SPECTRA has
    # already let go of, and drops the hold on his away automations. A
    # no-op (one file stat) on every night that opened no window — which is
    # every night on a host with no River configured.
    await close_night_window(run, night_window.WHY_FINISHED)
    if run.state == STATE_RUNNING:
        if run.pending_stop:
            # `abort()` STAGED this before its own remaining awaits and
            # reached here first — apply ITS decision, not the ordinary
            # default, so a night it stopped never reads as having quietly
            # completed. `abort()`'s own later pass fills in `run.abort`
            # with the fields only it ever learns (see there).
            run.state = run.pending_stop["end_state"]
            run.detail = run.pending_stop["detail"]
            run.pending_stop = {}
        else:
            run.state = STATE_COMPLETE
            run.detail = run.detail or "The night's declared queue finished."
    run.ended = run.ended or time.time()
    # STAMPED AND SAVED BEFORE THE EXIT REPORT, which takes a real network
    # read of every fixture: the house restores its own envelope off this
    # state, and it must not queue behind our paperwork.
    save_night(run)
    # CLOSE THIS NIGHT'S REDARKEN WINDOW, right after the terminal state is
    # stamped and saved (HOUS-319-10 item 1) — a no-op for a night that
    # never redarkened. Covers every way `_work()`'s own try/except/finally
    # can have already set `run.state` (STATE_FAILED above, STATE_REFUSED
    # in `_run_calibration`, or STATE_COMPLETE a moment ago): `_finish()`
    # runs on every one of those paths, always after the state its own
    # exit can already carry is final.
    night_held_dark.mark_night_terminal(run.id)
    try:
        report = (await build_exit(run)).as_dict()
        report["witness"] = witness_summary(run)
        run.exit_report = report
    except Exception:                                   # noqa: BLE001
        logger.exception("night run %s: the exit report failed", run.id)
        run.exit_report = {
            "verified_at_the_light": False,
            "summary": ("The fixtures could not be read back at the end of "
                        "this run, so nothing here says whether the room is "
                        "dark. Check it.")}
    save_night(run)
    # THE NIGHT IS OVER, so nothing is gated by its token any more
    # (HOUS-372-12). Last, after every give-back and every write: while
    # this night is still closing out, a stop arriving must still be able
    # to reach whatever is in flight. A pressed map at breakfast then
    # starts with no token installed, exactly as it did before this
    # existed, and the next night mints its own regardless — the counter
    # `run_stop` latches against only ever goes up.
    _release_stop_token()
    logger.warning("night run %s: %s — %s", run.id, run.state,
                   (run.exit_report or {}).get("summary", ""))


def witness_summary(run: NightRun) -> dict:
    """WHAT THE CONTAMINATION WITNESS SAID ABOUT THIS NIGHT, on the exit
    report, because River's instruction is explicit: an unavailable witness
    is NAMED there rather than left as a silence.

    `unclaimed` is the number that matters and it is deliberately not folded
    into `clean`: a capture nobody could check is KEPT and makes NO CLEAN
    CLAIM. "We could not check" and "we checked and it was fine" are
    different facts and only one of them is evidence — the same distinction
    this report already draws between a fixture that reads DARK and one that
    could not be read at all."""
    from spectra.services import witness as witness_mod
    totals = {"clean": 0, "contaminated": 0, "unclaimed": 0}
    for item in (run.queue or {}).get("items") or []:
        counts = ((item.get("run") or {}).get("witness")) or {}
        for key in totals:
            totals[key] += int(counts.get(key) or 0)
    configured = witness_mod.configured()
    if not configured:
        line = ("No contamination witness is configured on this host, so "
                "nothing checked whether the house changed light during "
                "these captures. Every capture is kept and none of them "
                "claims to be clean.")
    elif totals["contaminated"]:
        line = (f"{totals['contaminated']} capture(s) were taken while the "
                f"house changed light and were re-taken; {totals['clean']} "
                f"came back clean" +
                (f"; {totals['unclaimed']} could not be checked and make no "
                 f"clean claim." if totals["unclaimed"] else "."))
    elif totals["unclaimed"]:
        line = (f"{totals['unclaimed']} capture(s) could not be checked "
                f"against the house's own record — they are KEPT and stamped "
                f"and make no clean claim; {totals['clean']} came back "
                f"clean.")
    else:
        line = (f"All {totals['clean']} capture(s) were checked against the "
                f"house's own record and nothing outside this run's fixtures "
                f"changed light while they were taken.")
    return {"configured": configured, "summary": line, **totals}


async def build_exit(run: NightRun):
    """THE HONEST EXIT for this night — `night_exit.build` wired to the live
    room. Kept as its own function so a test can drive it against a headless
    pipeline without starting a night.

    It reads through `run.instruments` when the exit captured them — a
    self-taken night has already given the room back by this point and the
    live stack is down, so the handles taken before the release are the only
    thing left that can ask a fixture what it is emitting. Falls back to the
    live stack, which is exactly what every night did before this.

    IT TELLS THE REPORT WHETHER THE ROOM WAS KEPT (HOUS-372-7 item 4), from
    this night's OWN record and all three parts of it: `redarkened` says
    the night never took the room, `restored` says a restore was attempted
    on it, and `verified` says that attempt actually landed —
    `night_held_dark.restore()` sets `restored=True` the moment it claims
    the snapshot, BEFORE it touches a single effect or device, and leaves
    it True even when the restore raises; `verified` is the field that
    turns False then. All three true and a lit run fixture is the restore
    having worked; any false and the UNEXPLAINED alarm stands, which is
    the whole point of keeping it — a redarken whose restore did not land
    leaves fixtures half-restored or the engine still on paper, and is
    exactly the night that owes somebody an explanation. Read here rather
    than inside `night_exit` because this record is the night's, and
    `build_exit` is already the one seam that wires the live room to it.

    AND IT TELLS THE REPORT WHICH FIXTURES THE MODE HOLDS OFF (HOUS-372-9,
    House's review of PR 598) — `show_output.base_snapshot()["states"]`,
    read here for the same reason the record is: this is the seam that
    knows the live room. A kept room is no excuse for one of those being
    LIT; `verified` cannot catch it, because `restore()` sets that when
    nothing raised rather than from a reading of a light, and a sconce the
    mode has off that was powered up for the readings and left on is the
    likeliest stuck light of all at 1 AM. READING THIS AT EXIT TIME IS ONLY
    MEANINGFUL BECAUSE OF ITEM 1'S OWN FIX: until the gate stopped
    answering "refused" under a night, every night lifted the whole base
    and this would have read empty."""
    from spectra.services import night_exit, show_output
    from spectra.services.live_host import live
    inst = run.instruments
    if inst is None:
        inst = await capture_instruments(run)
    entries = inst.entries or await _device_listing()
    redarken = run.redarken or {}
    try:
        states = show_output.base_snapshot()["states"]
        mode_off = {d for d, state in states.items() if state == "dark"}
    except Exception:                                   # noqa: BLE001
        # An unreadable base is not evidence the mode holds nothing off —
        # but it is also not a licence to invent an alarm, and the report
        # must still be produced. Fall back to naming no fixture mode-off,
        # which leaves every attribution exactly as it was before this
        # argument existed.
        logger.exception("night run %s: the house base could not be read "
                         "for the exit report", run.id)
        mode_off = set()
    return await night_exit.build(
        device_entries=entries, devices_by_id=inst.devices_by_id,
        run_device_ids={str(f.get("id")) for f in run.fixtures},
        shielded_devices=shielded_devices(entries),
        host=inst.host if inst.host is not None else getattr(live, "host", None),
        room_kept_on_show=bool(redarken.get("redarkened")
                               and redarken.get("restored")
                               and redarken.get("verified")),
        mode_off_devices=mode_off)


# ── the crash ──────────────────────────────────────────────────────────────

def stamp_crashed_night(run_id: str, detail: str, give_back=None,
                        redarken=None) -> dict:
    """RE-POST A TERMINAL STATE FOR A NIGHT NOBODY CLOSED — the paperwork
    half of `night_take.recover_orphaned_take`, kept here because this
    module owns the record's shape and its store.

    THE STORED STATE IS `failed`, NOT A NEW WORD. River's side branches on
    `active`, one boolean derived from `ENDED_STATES`, and `failed` is
    already in it — so a crashed night reads as over the instant this lands
    and her re-dark fires normally. WHAT it was is carried by `refusal`
    ("crashed") and by the sentence, which is exactly the split the seam's
    addendum 10 uses for every other decline: branch on the boolean, treat
    the machine word as a label for the log. Inventing a state word for a
    frozen contract is how a seam breaks quietly.

    IT ONLY EVER STAMPS A RECORD STILL READING `running`. A night that was
    ended properly and then crashed something else has already said what it
    was; overwriting that with "crashed" would replace a true ending with a
    guess.

    AN UNREADABLE RUN ID FALLS BACK TO THE SOLE RUNNING ROW. A take snapshot
    that will not parse still proves a night held the room (`give_back`'s own
    reason), but carries no run id to match on — and a blank id matching
    nothing here left that night's own stored record stuck at `running` for
    the stray scan to pick up later with the wrong, no-take sentence. Only
    one night is ever running at cold start (the stray scan sweeps every
    other one the moment it runs), so when exactly one row still reads
    `running` and the caller has no id of its own, that row IS the orphan;
    two or more, or none, is genuinely ambiguous and is left for the stray
    scan instead of guessing."""
    nights = load_nights()
    target = None
    if run_id:
        for row in reversed(nights):
            if row.get("run_id") == run_id:
                target = row
                break
    else:
        running = [row for row in nights if row.get("state") == STATE_RUNNING]
        if len(running) == 1:
            target = running[0]
    if target is None:
        # The snapshot names a run this store has never heard of, or names
        # nothing at all — a crash between the snapshot write and the
        # night's own first save. There is no record to stamp and inventing
        # one would be inventing a night; the room has still been given
        # back, which was the load-bearing half.
        logger.warning("night run: no stored record for orphaned night %r — "
                       "nothing to stamp (the room has been given back)",
                       run_id)
        return {}
    if target.get("state") != STATE_RUNNING:
        logger.warning("night run: orphaned night %s already reads %r — "
                       "left alone", run_id, target.get("state"))
        return dict(target)
    target_run_id = str(target.get("run_id") or "")
    take = dict(target.get("take") or {})
    if give_back is not None:
        result = give_back.as_dict() if hasattr(give_back, "as_dict") \
            else dict(give_back)
        take = night_take.merge_announcement(take, result)
    redarkened = dict(target.get("redarken") or {})
    if redarken is not None:
        result = redarken.as_dict() if hasattr(redarken, "as_dict") \
            else dict(redarken)
        redarkened = night_held_dark.merge_announcement(redarkened, result)
    target["state"] = STATE_FAILED
    target["refusal"] = "crashed"
    target["detail"] = detail
    target["ended"] = time.time()
    target["take"] = take
    target["redarken"] = redarkened
    # IN PLACE, NOT APPENDED. `last_night()` reads `nights[-1]` — moving the
    # stamped row to the end would let an OLDER night that crashed before
    # this fix, and still reads `running`, jump past every properly-ended
    # night newer than it and read as the latest ending the moment this
    # lands. Any other row sharing this run_id (a store that somehow holds
    # a duplicate) is dropped rather than kept twice.
    kept = [target if row is target else row for row in nights
            if row is target or row.get("run_id") != target_run_id]
    _atomic_write(_runs_path(), {"nights": kept[-MAX_STORED_NIGHTS:]})
    _disk_cache.update({"key": None, "night": None})
    logger.critical("night run %s: stamped FAILED (crashed) and re-posted — "
                    "%s", target_run_id or run_id, detail)
    return dict(target)


def confirm_crashed_redarken(run_id: str, detail: str, redarken) -> dict:
    """THE CONFIRMATION HALF's OWN UPDATE PATH (HOUS-319-1 revision round 3,
    item 4) — called only from `night_held_dark.confirm_crash_resume()`,
    after `recover_orphaned_redarken()` above has already run `stamp_crashed_
    night()` once for this same `run_id` and landed it at `state=failed,
    refusal="crashed"`. `stamp_crashed_night()`'s own STATE_RUNNING guard
    exists to stop a crash stamp from overwriting an ending that already
    landed some OTHER way — it is not meant to block this call, which is
    always the deliberate second half of a stamp this module itself just
    wrote. Routing this update back through that guard made it an
    unreachable no-op: the record already reads `failed` by the time this
    runs, every time.

    Matches on `run_id` AND `refusal == "crashed"` rather than reopening the
    guard for every `failed` record, so this can never touch a night that
    reached `failed` some other way.

    TWO FOLLOW-UP FIXES (HOUS-319-4): first, this rebuilds the store with
    the row kept AT ITS ORIGINAL INDEX rather than moved to the end — the
    same ordering mistake PR 582's own revised `stamp_crashed_night()`
    fixes for the crash stamp itself, now matched here so the crash and its
    later confirmation agree on where the night sits in the list. Second,
    `detail` (the caller's RESTORE sentence — "SPECTRA never released it —
    it stays exactly as it was found...") is folded into `redarkened` only,
    never written over the night's own top-level `detail`: that field
    keeps the CRASH sentence `stamp_crashed_night()` put there, since the
    crash — not the restore — is still the reason this night ended. The
    restore sentence lives in `redarkened["detail"]`, where
    `night_held_dark.merge_announcement()` already puts it."""
    nights = load_nights()
    index = None
    target = None
    for i in range(len(nights) - 1, -1, -1):
        row = nights[i]
        if run_id and row.get("run_id") == run_id \
                and row.get("refusal") == "crashed":
            index = i
            target = row
            break
    if target is None:
        logger.warning("night run: no crashed record for orphaned night "
                       "%r to confirm — left alone", run_id)
        return {}
    redarkened = dict(target.get("redarken") or {})
    result = redarken.as_dict() if hasattr(redarken, "as_dict") \
        else dict(redarken)
    redarkened = night_held_dark.merge_announcement(redarkened, result)
    target["redarken"] = redarkened
    kept = list(nights)
    kept[index] = target
    _atomic_write(_runs_path(), {"nights": kept[-MAX_STORED_NIGHTS:]})
    _disk_cache.update({"key": None, "night": None})
    logger.critical("night run %s: confirmed the crash-recovery resume "
                    "result — %s", run_id, detail)
    return dict(target)


def _stamp_stray_running_nights(*, now: Optional[float] = None) -> list[dict]:
    """EVERY STORED NIGHT STILL READING `running` AT COLD START, stamped
    FAILED-BY-CRASH here — not only the one a take snapshot or a window
    marker happens to name.

    THE RULE, AND WHY THIS ONE: no night can genuinely be `running` in a
    process that has just started — the in-memory record that state lives
    on (`current`) does not survive a restart, so a stored `running` is
    proof of a crash BY CONSTRUCTION, with or without a take snapshot and
    with or without a window marker. The take snapshot alone (what this
    file had before) only ever caught a SELF-TAKEN night; a night that ran
    on a room SPECTRA already held writes no snapshot at all (`night_take`'s
    own docstring: "a night that did not take the room never gives it
    back"), so its crashed record sat at `running` forever, `last_night()`
    kept reading it with `current` None, and `status_brief()` said `active`
    true until some later night overwrote it — River's re-dark and Home
    Assistant's night record never saw it end. Scanning every stored record
    rather than trusting the window marker's `run_id` also covers a host
    with no River window configured at all (no marker ever written) and a
    crash that landed before the marker itself landed.

    CALLED AFTER THE TAKE RECOVERY AND THE WINDOW RECOVERY, NEVER BEFORE —
    the self-taken night's own record is stamped once, by
    `night_take.recover_orphaned_take()` (which reaches this module's
    `stamp_crashed_night` on the room's own snapshot's run_id), and by the
    time this scan runs that record no longer reads `running` and is left
    alone — `stamp_crashed_night`'s own refusal to re-stamp an ended night
    is what keeps that true. The window for any of these stray nights has
    already been closed by `night_window.recover_orphaned_window()` run just
    before this — so every stray night this stamps is stamped on a room
    already given back, exactly as `_finish`'s own order lands the room and
    the window before the terminal state."""
    now = now if now is not None else time.time()
    stamped: list[dict] = []
    for row in load_nights():
        if row.get("state") != STATE_RUNNING:
            continue
        run_id = str(row.get("run_id") or "")
        started = float(row.get("started") or 0.0)
        held_for = max(0.0, now - started) if started else 0.0
        detail = mapping_refusals.night_crashed_mid_run_no_take(
            run_id, held_for)
        stamped.append(stamp_crashed_night(run_id, detail))
    return stamped


async def recover_orphaned_night() -> dict:
    """THE COLD-START ENTRY POINT, called from `spectra/app.py`'s lifespan
    BEFORE `handover.resume_own_room()`.

    THE ORDER IS LOAD-BEARING AND IT IS THE WHOLE POINT. A crash mid
    self-taken night leaves the ownership record saying SPECTRA owns; the
    resume would then re-activate the stack and resume his show, which is
    his house coming on at 2am — the exact failure the quiet take exists to
    avoid, arriving through a door the take itself never opens. Recovery
    releases the room first, so the resume sees a released room and takes
    its own unchanged early return.

    A no-op with nothing on disk, which is every ordinary start.

    AND A REDARKENED HELD ROOM, INDEPENDENTLY OF THE TAKE (HOUS-319-1) —
    called here too, ahead of `resume_own_room()`, for this module's own
    bookkeeping reason (its own docstring: this is paperwork only, since
    ownership was never touched and the resume a few lines later in
    `app.py` brings the show back regardless of whether this call ran
    first). A night on an already-held room never wrote a take snapshot,
    so this is gated on its own marker and never on the take's."""
    result = await night_take.recover_orphaned_take()
    out = result.as_dict()
    out["redarken"] = (await night_held_dark.recover_orphaned_redarken()
                       ).as_dict()
    # AND THE WINDOW, INDEPENDENTLY OF THE TAKE. A window can be open with
    # no take behind it at all — a night on a room SPECTRA already held
    # still asks River for the mains — so this is gated on its own marker
    # and never on the take's snapshot.
    out["window"] = await night_window.recover_orphaned_window()
    # AND EVERY STORED NIGHT STILL READING `running`, LAST — after the room
    # and the window are both already back, so a stray night here is never
    # stamped ahead of either (see `_stamp_stray_running_nights`'s own
    # section for why this order and why this rule, HOUS-310-1).
    out["stray"] = _stamp_stray_running_nights()
    return out


# ── aborting ───────────────────────────────────────────────────────────────

async def abort(trigger: dict, *, grace_s: float = ABORT_GRACE_S,
                sleep=asyncio.sleep, clock=time.monotonic) -> dict:
    """THE ONE STOP ENDPOINT — three different facts arriving through it.

    A TOUCHED HOUSE IS HIS HOUSE: `Sleeping` went off, or he reached for a
    light. Home Assistant forwards both here, and they are the same act.

    HIS MORNING ROUTINE (`event: "morning-routine"`, ~05:50 daily) arrives
    here too, does exactly the same three things to the room, and is
    RECORDED AS A DIFFERENT OUTCOME: `ended_by_morning`, an ordinary ending.
    It is what stopped SPECTRA at 05:50 on 2026-09-01 with nobody pressing
    anything, and a night that ran until his morning ran exactly as long as
    it was ever going to. Folding it into `aborted` would make every
    ordinary night read as an incident, which is how a record stops being
    read.

    THIS SIDE HAS NO PLANNED-END CONCEPT OF ITS OWN, stated rather than
    invented: the queue walks a declared list and each run is bounded by the
    hold's own ceiling; nothing here schedules against a clock, so there is
    no dawn line to teach about his morning. His morning routine IS the hard
    end bound, and it arrives as this event.

    THE ORDER IS THE SEMANTICS, and each step is existing machinery:

      1. `session.run_abort` — the run in flight stops at its next capture
         boundary and reports `partial` WITH ITS FOOTPRINTS KEPT
         (`room_mapping` checks this before every emitter). Set first,
         because a run that stops itself reverts the room tidily.
      2. `capture_queue.stop()` — nothing further starts.
      3. a SHORT bounded grace for (1) to land, then
      4. `close_hold()` REGARDLESS. The promise is his dark room back within
         seconds, not a tidy run; the hold's revert is idempotent, so doing
         it here when the run already did costs nothing.

    Then his power state goes back (the `night_power.owned` context exits on
    the run task's own way out) and the exit report is read at the light.

    THE STATE IS STAMPED AFTER THE ROOM IS BACK, NOT BEFORE — deliberately.
    The house restores its own "Dark Music" envelope off this run's state, so
    flipping it the instant the push arrives would tell the house to restore
    while we are still mid-capture in a dark room. It flips when the room is
    genuinely his again, which is a few seconds later at most.

    THE RESPONSE CARRIES THE STATE TOO, so the house never has to wait for
    its next status poll to learn the outcome: `state` and
    `ended_by_morning` are the same words `status_brief()` will report.

    Returns immediately-useful facts rather than the whole record: an
    unattended caller fired this and is not going to read a 40kB body."""
    from spectra.services import capture_runs as runs_mod
    from spectra.services import flare_preview_hold, mapping_session

    global _stop_mark, _stop_source
    source = str(trigger.get("event") or trigger.get("source") or "")
    # MARKED FIRST AND UNCONDITIONALLY, before anything else this function
    # does — including the cases where there is no night to stop. See
    # `_stop_mark`: a take in flight is the one window where a stop has
    # nothing to act on yet, and `start()` reads this to close it.
    _stop_mark, _stop_source = time.monotonic(), source
    by_morning = source == mapping_refusals.MORNING_ROUTINE
    detail = (mapping_refusals.night_ended_by_morning() if by_morning
              else mapping_refusals.night_aborted(source))
    end_state = STATE_ENDED_BY_MORNING if by_morning else STATE_ABORTED
    was_running = running()
    # AND THE THIRD LIMB OF THE STOP (HOUS-372-12), set here beside the
    # other two and never conditionally. `session.run_abort` is cleared by
    # every stage that is about to use it, so on its own it stopped only
    # the stage that happened to be in flight: a stop during the lever
    # self-test was wiped by the pose check, and one during the pose check
    # was wiped by the first reading, which is how House counted a whole
    # pose check and both readings still lighting his room AFTER this
    # function had given it back. `run_stop` is the same fact with the
    # LIFETIME OF THE NIGHT instead of the stage, and the stages read it
    # before they start as well as between their steps.
    run_stop.stop(detail)

    sess = mapping_session.current
    told_run = False
    if sess is not None and not sess.closed and sess.run_abort is None:
        sess.run_abort = detail
        told_run = True
    stopped_queue = capture_queue.stop()

    # THE DECISION IS STAGED HERE, NOW — before this function's first await,
    # in the same breath as the stop above, with nothing between them a
    # concurrent task could observe separately. `_work()`'s own task can
    # reach `_finish()`'s fallback the instant its capture resolves, with
    # none of the awaits still ahead of this call (the grace loop below,
    # `close_hold`, `give_room_back`, `restore_held_room`,
    # `close_night_window`) — so without this, `_finish()` could stamp
    # STATE_COMPLETE on a night this call has already stopped. This does
    # NOT touch `run.state`/`run.ended`/the record itself: the house
    # restores off `run.state`, and it still only flips once the room is
    # actually back, exactly as it always has — see `pending_stop`.
    run = current
    if run is not None and run.state == STATE_RUNNING:
        run.pending_stop = {"end_state": end_state, "detail": detail}

    # Give the run in flight its chance to land its own revert, bounded.
    deadline = clock() + max(0.0, grace_s)
    while runs_mod.running() is not None and clock() < deadline:
        await sleep(ABORT_POLL_S)
    landed = runs_mod.running() is None

    reverted = await flare_preview_hold.close_hold()

    # THE ROOM, THEN THE PAPERWORK — and in a self-taken night the room is
    # not his again until it is RELEASED, not merely until the hold reverts.
    # So the give-back goes here, between the stop and the stamp, and it
    # runs before the state that wakes River's own re-dark.
    #
    # It is a no-op on every night that did not take the room (gated on
    # `night_take`'s snapshot), and idempotent against the run task's own
    # `_finish`, which reaches the same call moments later.
    give_back: dict = {}
    redarken_restored: dict = {}
    window_closed: dict = {}
    if run is not None:
        give_back = await give_room_back(
            run, night_take.WHY_MORNING if by_morning
            else night_take.WHY_ABORTED)
        # AND A REDARKENED HELD ROOM, same ordering, same reasoning
        # (HOUS-319-1) — it is never his again as "driving the house's
        # current mode" until this lands, not merely until the hold
        # reverts. No-op on every night that did not redarken anything.
        redarken_restored = await restore_held_room(
            run, night_held_dark.WHY_MORNING if by_morning
            else night_held_dark.WHY_ABORTED)
        # AND THE WINDOW, straight after the room — his away automations
        # come off hold on the same "within seconds" promise the dark room
        # is on, rather than waiting for the run task to finish closing
        # out. Idempotent and marker-gated, so `_finish` reaching the same
        # call moments later is a no-op that says so.
        window_closed = await close_night_window(
            run, night_window.WHY_MORNING if by_morning
            else night_window.WHY_ABORTED)

    if run is not None and run.state == STATE_RUNNING:
        run.state = end_state
        run.detail = detail
        run.ended = time.time()
        run.pending_stop = {}
    # `run.abort` IS BUILT HERE EITHER WAY — whether this call's own check
    # just above just stamped `run.state`, or `_finish()` got there first
    # off the decision staged at the top of this call (`run.state` already
    # reads `end_state`, `run.abort` still empty): the fields below are
    # only ever known this late, and filling them in never re-decides the
    # state that is already on the record.
    if run is not None and run.state == end_state and not run.abort:
        run.abort = {"trigger": dict(trigger), "told_run": told_run,
                     "stopped_queue": stopped_queue,
                     "run_landed_itself": landed,
                     "hold_reverted_here": bool(reverted.get("reverted")),
                     "gave_room_back": bool(give_back.get("given_back")),
                     "redarken_restored": bool(
                         redarken_restored.get("restored")),
                     "closed_window": bool(window_closed)}
        save_night(run)
        # CLOSE THIS NIGHT'S REDARKEN WINDOW here too (HOUS-319-10 item 1),
        # but ONLY IF THE IN-FLIGHT CAPTURE ACTUALLY LANDED (HOUS-319-11
        # item 1): the run in flight still holds `capture_runs`' own lock
        # for as long as `landed` is False (a capture can easily outlast
        # the short abort grace on a long exposure), and closing the
        # redarken window while that lock is still held hands the
        # whole-room hold straight back to "camera_run" — widening it onto
        # every out-of-scope fixture at the exact moment someone got up.
        # When `landed` is False, leave the window open and trust
        # `_finish()`'s own call (which the run task reaches only after
        # its capture has actually released that lock) to close it; the
        # morning/stop path still wins the race whenever its own capture
        # DID land before the grace ran out, and `_finish()`'s later call
        # is then a no-op, same as today.
        if landed:
            night_held_dark.mark_night_terminal(run.id)

    return {"aborted": was_running, "state": end_state,
            # WHETHER THE ROOM WENT BACK, IN THE REPLY. The house restores
            # its own envelope off this response rather than waiting for its
            # next poll, and on a self-taken night "is it mine again" is the
            # question that reply has to answer.
            "gave_room_back": bool(give_back.get("given_back")),
            "room_owner": give_back.get("given_back_to", ""),
            # WHETHER A REDARKENED HELD ROOM WENT BACK TO ITS LIVE SHOW, for
            # the same reason (HOUS-319-1) — never both this and
            # `gave_room_back` true on the same night.
            "redarken_restored": bool(redarken_restored.get("restored")),
            # WHETHER HIS AWAY AUTOMATIONS CAME OFF HOLD, in the reply, for
            # the same reason the room owner is: the house acts on this
            # response rather than waiting for its next poll.
            "closed_window": bool(window_closed),
            "ended_by_morning": by_morning, "detail": detail,
            "run_id": run.id if run is not None else None,
            "told_run": told_run, "stopped_queue": stopped_queue,
            "run_landed_itself": landed,
            "hold_reverted_here": bool(reverted.get("reverted")),
            # The exit report is read at the LIGHT and takes real network
            # reads of every fixture; it lands on the RECORD (and on
            # GET /night-run/fixtures) as the run task finishes closing out,
            # rather than holding this response open past its "within
            # seconds" promise. "pending" is honest; a fabricated empty
            # report would not be.
            "exit": (run.exit_report if run is not None and run.exit_report
                     else "pending")}
