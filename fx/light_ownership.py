"""Light ownership — the ONE record of who owns the room (SpotFX-authored).

The Admiral's architecture decision, binding: one-at-a-time ownership — the
room has exactly ONE writer or none, never two; every change of hands is an
explicit safe handover. This module is that record and its state machine, in
the shared library so every reader uses the SAME implementation. stdlib only.

SPECTRA IS THE ONLY WORLD (the Admiral, 2026-12-24: "we don't ever use the
old spotfx world or old ledfx, only spectra"). The second world this record
once arbitrated — `spot-effects`, where an external LedFX program streamed to
the devices — is gone from the code. `owner` can settle on `spectra`,
`engine` or `released`.

The record (storage/spectra/ownership.json) has ONE `owner` field — it
cannot express two owners. Its values:

    spectra        SPECTRA's in-process fx/ pipeline drives the devices.
    engine         another engine, outside this process, holds the lights:
                   no write path is granted here, the release handle is
                   refused (releasing would let a take back in without the
                   counter), and the way back is a handover carrying the
                   record's current `switch` counter. Not in WORLDS: nothing
                   in this process can be handed TO it or write for it.
    handing-over   the two-step switch is in flight: NO write path is
                   granted. The `handover` block carries from/to, the
                   current step, and a token only the orchestrator holds.
    released       THE PANIC HANDLE (spectra/services/release.py) AND THE
                   SHIPPED DEFAULT: nobody drives the devices — Home
                   Assistant and the fixtures' own firmware own the room.
                   No write path is granted — same as handing-over, but
                   there is no new writer coming up and no two-step:
                   release() is a single atomic step straight from a settled
                   owner. The way back is the NORMAL guarded handover
                   (begin_handover treats "released" as an ordinary
                   from-world, so run_handover's readiness gate and
                   quiesce/activate machinery apply unchanged) — see
                   spectra/services/handover.py's from_world==RELEASED
                   handling: there is nothing to quiesce, so that step is
                   skipped, and a failed activation lands back at released
                   (nothing to "restore" — released was already the safe
                   state).

`switch` counts the changes of engine. Whoever records `engine` raises it, so
a way back asked for on an older change is refused. A record that never
changed engine has no `switch` key.

Exactly-one-owner is enforced by construction, not convention:
  - writes_allowed(world) is consulted by the write choke point
    (spectra/services/fx_seam); handing-over and released grant nothing.
  - Device-layer activation (FxHost with non-dummy devices) requires an
    ActivationGrant minted here, mintable only when the record grants
    SPECTRA the room — and re-validated against the live record at use time.
  - Every transition validates the expected current state under an exclusive
    file lock (two orchestrators cannot interleave), and the handover steps
    are ordered: activation cannot be granted until the quiesce step is
    marked complete, so the new writer cannot start before the old one
    stopped.

A missing or unreadable record — INCLUDING one left behind by the retired
world, whose `owner` this module no longer knows — means `released`: nobody
drives the room. SPECTRA's gates fail CLOSED (they need an affirmative
grant), and the way up from released is the guarded handover.

Failure landings: abort() lands the record back at the from-world from any
handover step. A handover orphaned by a crash is landed by
recover_stale_handover() (called at startup; age-gated so a live
orchestrator in another process is never fought).
"""
from __future__ import annotations

import fcntl
import json
import logging
import os
import secrets
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

logger = logging.getLogger(__name__)

_REPO_ROOT = Path(__file__).resolve().parent.parent
OWNERSHIP_FILE = _REPO_ROOT / "storage" / "spectra" / "ownership.json"

SPECTRA = "spectra"
HANDING_OVER = "handing-over"
RELEASED = "released"
ENGINE = "engine"
#: Every world that can own the room. SPECTRA is the only one left: the
#: second world this record once arbitrated is retired (module docstring).
#: The STATE MACHINE below stays generic over this tuple rather than hard-
#: coding one name — the never-two-writers ordering it enforces is the
#: Admiral's architecture decision, and the offline handover proofs
#: (tests/test_handover.py) exercise it by naming a second world here.
WORLDS = (SPECTRA,)


def _settled_owners() -> tuple[str, ...]:
    """Valid values of OwnershipRecord.owner besides HANDING_OVER (which
    carries its own `handover` block and is validated separately in
    load()). Read through WORLDS at call time, never snapshotted."""
    return WORLDS + (RELEASED, ENGINE)

STEP_QUIESCING = "quiescing"
STEP_ACTIVATING = "activating"
STEPS = (STEP_QUIESCING, STEP_ACTIVATING)

# Any real handover lands in well under this (service stop/start in seconds,
# the Hue DTLS handshake budget is 6 s). Past it, a handing-over record is a
# crash orphan, not an in-flight switch.
HANDOVER_STALE_S = 120.0

HISTORY_LIMIT = 50

#: Written beside `switch`, so a record that never named `engine` keeps the
#: four keys it always had. A higher number than this code knows is read as
#: `engine`: it grants nothing and only the counter takes the lights back.
RECORD_FORMAT = 1


class OwnershipError(RuntimeError):
    """A transition or grant the record refuses. Callers land single-owner."""


@dataclass
class Handover:
    from_world: str
    to_world: str
    step: str
    started_at: float
    token: str

    def to_json(self) -> dict:
        return {"from": self.from_world, "to": self.to_world,
                "step": self.step, "started_at": self.started_at,
                "token": self.token}

    @classmethod
    def from_json(cls, data: dict) -> "Handover":
        return cls(from_world=data["from"], to_world=data["to"],
                   step=data["step"], started_at=float(data["started_at"]),
                   token=data["token"])


@dataclass
class OwnershipRecord:
    owner: str = RELEASED
    handover: Optional[Handover] = None
    updated_at: float = 0.0
    history: list[dict] = field(default_factory=list)
    switch: int = 0

    def to_json(self) -> dict:
        data = {"owner": self.owner,
                "handover": self.handover.to_json() if self.handover else None,
                "updated_at": self.updated_at,
                "history": self.history}
        if self.switch:
            data["switch"] = self.switch
            data["format"] = RECORD_FORMAT
        return data


def _default_record() -> OwnershipRecord:
    return OwnershipRecord()


def load() -> OwnershipRecord:
    """Read the record; a missing or unreadable file — including one whose
    `owner` names the retired world — is the shipped default (`released`:
    nobody drives the room). Never raises: the write gates must always get
    an answer, and the safe answer grants nothing."""
    try:
        data = json.loads(OWNERSHIP_FILE.read_text())
        if int(data.get("format", RECORD_FORMAT)) > RECORD_FORMAT:
            logger.error("light ownership: %s is written in a newer format "
                         "(%s) — granting nothing", OWNERSHIP_FILE,
                         data.get("format"))
            return OwnershipRecord(owner=ENGINE,
                                   history=list(data.get("history", [])),
                                   switch=int(data.get("switch", 0)))
        owner = data.get("owner")
        handover = data.get("handover")
        if owner == HANDING_OVER:
            if not handover:
                raise ValueError("handing-over with no handover block")
            return OwnershipRecord(
                owner=owner, handover=Handover.from_json(handover),
                updated_at=float(data.get("updated_at", 0.0)),
                history=list(data.get("history", [])),
                switch=int(data.get("switch", 0)))
        if owner not in _settled_owners():
            raise ValueError(f"unknown owner {owner!r}")
        return OwnershipRecord(
            owner=owner, handover=None,
            updated_at=float(data.get("updated_at", 0.0)),
            history=list(data.get("history", [])),
            switch=int(data.get("switch", 0)))
    except FileNotFoundError:
        return _default_record()
    except Exception as exc:
        logger.error("light ownership: unreadable record %s (%r) — treating "
                     "as the shipped default (%s: nobody drives the room)",
                     OWNERSHIP_FILE, exc, RELEASED)
        return _default_record()


def _save(record: OwnershipRecord) -> None:
    record.updated_at = time.time()
    record.history = record.history[-HISTORY_LIMIT:]
    OWNERSHIP_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = OWNERSHIP_FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(record.to_json(), indent=2))
    os.replace(tmp, OWNERSHIP_FILE)


def _note(record: OwnershipRecord, event: str, detail: str, **more) -> None:
    record.history.append({"at": time.time(), "event": event, "detail": detail,
                           **more})
    logger.warning("light ownership: %s — %s", event, detail)


class _Locked:
    """Exclusive cross-process lock for read-modify-write transitions. Plain
    reads don't lock (atomic replace keeps them consistent)."""

    def __enter__(self):
        OWNERSHIP_FILE.parent.mkdir(parents=True, exist_ok=True)
        self._fh = open(OWNERSHIP_FILE.with_suffix(".lock"), "w")
        fcntl.flock(self._fh, fcntl.LOCK_EX)
        return self

    def __exit__(self, *exc):
        fcntl.flock(self._fh, fcntl.LOCK_UN)
        self._fh.close()
        return False


def _transition(mutate: Callable[[OwnershipRecord], None]) -> OwnershipRecord:
    with _Locked():
        record = load()
        mutate(record)          # raises OwnershipError to refuse; nothing saved
        _save(record)
        return record


def engine_holds() -> bool:
    """Does the record name the other engine? For the senders that are not
    already behind writes_allowed() or an activation grant."""
    return load().owner == ENGINE


def yield_to_engine(switch: int) -> OwnershipRecord:
    """owner=spectra or released → engine at the switch's counter. One atomic
    step, taken BEFORE the drawing stack stops: every write gate sheds at once.

    The counter only moves forward, so a late or repeated order changes
    nothing. The same counter while `engine` already holds is accepted, so a
    caller that lost the reply can ask again; after a take back it is refused,
    because the counter it carries is no longer newer than the record's."""

    def mutate(record: OwnershipRecord) -> None:
        if record.owner == HANDING_OVER:
            raise OwnershipError("a handover is already in flight")
        if record.owner == ENGINE and switch == record.switch:
            _note(record, "engine_repeat", f"already engine at switch {switch}")
            return
        if switch <= record.switch:
            raise OwnershipError(
                f"old switch counter {switch}: the record is at "
                f"{record.switch}")
        _note(record, "engine_holds",
              f"{record.owner} → engine at switch {switch}")
        record.owner = ENGINE
        record.switch = switch

    return _transition(mutate)


# ── Write grants (the never-two-writers predicates) ──────────────────────────

def writes_allowed(world: str) -> bool:
    """May `world`'s light write plane run right now? handing-over grants
    NOTHING — during the switch nobody writes; the orchestrator's device
    activation runs under its own step-gated grant instead. So does
    `released`, the shipped default."""
    if world not in WORLDS:
        raise ValueError(f"unknown world {world!r}")
    return load().owner == world


@dataclass(frozen=True)
class ActivationGrant:
    """Proof that the record granted `world` the device layer. Minted only by
    mint_activation_grant(); consumers re-validate against the LIVE record
    (grant_valid) at use time, so a stale grant dies with the state that
    minted it."""
    world: str
    token: str


def _activation_permitted(record: OwnershipRecord, world: str) -> bool:
    if record.owner == world:
        return True
    return (record.owner == HANDING_OVER
            and record.handover is not None
            and record.handover.to_world == world
            and record.handover.step == STEP_ACTIVATING)


def mint_activation_grant(world: str) -> ActivationGrant:
    """Grant `world` the device layer: only when it owns the room outright,
    or a handover TO it has passed the quiesce gate (step=activating — the
    old writer is verified stopped). Anything else refuses."""
    if world not in WORLDS:
        raise ValueError(f"unknown world {world!r}")
    record = load()
    if not _activation_permitted(record, world):
        raise OwnershipError(
            f"device activation refused for {world!r}: owner={record.owner}"
            + (f" step={record.handover.step}" if record.handover else ""))
    token = (record.handover.token if record.handover
             else secrets.token_hex(8))
    return ActivationGrant(world=world, token=token)


def grant_valid(grant: Optional[ActivationGrant], world: str) -> bool:
    """Is this grant good NOW? Re-reads the record: a grant minted under a
    state that has since changed is dead."""
    if grant is None or grant.world != world:
        return False
    record = load()
    if not _activation_permitted(record, world):
        return False
    if record.handover is not None and grant.token != record.handover.token:
        return False
    return True


def require_grant(grant: Optional[ActivationGrant], world: str,
                  detail: str = "") -> None:
    if not grant_valid(grant, world):
        record = load()
        raise OwnershipError(
            f"live device layer refused for {world!r}"
            + (f" ({detail})" if detail else "")
            + f": owner={record.owner}, grant={'stale/absent' if grant else 'absent'}")


# ── The handover state machine ───────────────────────────────────────────────

def _require_counter(record: OwnershipRecord, switch: Optional[int]) -> None:
    if record.owner == ENGINE and switch != record.switch:
        raise OwnershipError(
            "the new engine holds the lights — only a handover carrying the "
            "switch's current counter takes them back")


def check_can_begin(to_world: str, switch: Optional[int] = None) -> None:
    """Pure read-only preflight of begin_handover's refusal conditions, so
    orchestrator gates that must run BEFORE the record moves (the readiness
    gate) don't shadow an already-owner / in-flight refusal with their own.
    begin_handover still re-validates atomically under its transition."""
    if to_world not in WORLDS:
        raise ValueError(f"unknown world {to_world!r}")
    record = load()
    if record.owner == HANDING_OVER:
        raise OwnershipError("a handover is already in flight")
    if record.owner == to_world:
        raise OwnershipError(f"{to_world} already owns the lights")
    _require_counter(record, switch)


def begin_handover(to_world: str, switch: Optional[int] = None,
                   request_id: Optional[str] = None) -> Handover:
    """owner=<from> → handing-over(step=quiescing). Refuses if `to_world`
    already owns or a handover is in flight — the two-step always starts
    from a settled single owner.

    `request_id` is the caller's own name for its request. It is kept on the
    `handover_begin` row and nowhere else, so a caller that never got its
    answer can still tell whether this hold came of its request."""
    if to_world not in WORLDS:
        raise ValueError(f"unknown world {to_world!r}")
    box: list[Handover] = []

    def mutate(record: OwnershipRecord) -> None:
        if record.owner == HANDING_OVER:
            raise OwnershipError("a handover is already in flight")
        if record.owner == to_world:
            raise OwnershipError(f"{to_world} already owns the lights")
        _require_counter(record, switch)
        handover = Handover(from_world=record.owner, to_world=to_world,
                            step=STEP_QUIESCING, started_at=time.time(),
                            token=secrets.token_hex(8))
        _note(record, "handover_begin",
              f"{handover.from_world} → {handover.to_world} (quiescing)",
              **({} if request_id is None else {"request_id": request_id}))
        record.owner = HANDING_OVER
        record.handover = handover
        box.append(handover)

    _transition(mutate)
    return box[0]


def _require_in_flight(record: OwnershipRecord, token: str) -> Handover:
    if record.owner != HANDING_OVER or record.handover is None:
        raise OwnershipError(f"no handover in flight (owner={record.owner})")
    if record.handover.token != token:
        raise OwnershipError("handover token mismatch — not your handover")
    return record.handover


def mark_quiesced(token: str) -> None:
    """step quiescing → activating: the orchestrator VERIFIED the old writer
    stopped (independently of the quiesce call's own claim). Only past this
    gate can the to-world mint its device-layer grant."""

    def mutate(record: OwnershipRecord) -> None:
        handover = _require_in_flight(record, token)
        if handover.step != STEP_QUIESCING:
            raise OwnershipError(f"cannot mark quiesced from step {handover.step}")
        handover.step = STEP_ACTIVATING
        _note(record, "handover_quiesced",
              f"{handover.from_world} outputs verified stopped; "
              f"{handover.to_world} may activate")

    _transition(mutate)


def commit(token: str, detail: Optional[str] = None) -> OwnershipRecord:
    """handing-over(activating) → owner=<to>. The new writer is up and
    verified; the room changes hands. `detail`, when given, is appended to
    the durable history note — the orchestrator uses it to name a PARTIAL
    take-back (the way back from `released` or `engine` committing over a device it
    could not bring up, spectra/services/handover.py) so the record itself
    says which light was skipped, not only a log line."""

    def mutate(record: OwnershipRecord) -> None:
        handover = _require_in_flight(record, token)
        if handover.step != STEP_ACTIVATING:
            raise OwnershipError(
                f"cannot commit from step {handover.step} — the quiesce gate "
                "was never passed")
        note = (f"{handover.to_world} owns the lights "
                f"(from {handover.from_world})")
        if detail:
            note += f" — {detail}"
        _note(record, "handover_commit", note)
        record.owner = handover.to_world
        record.handover = None

    return _transition(mutate)


def abort(token: str, reason: str) -> OwnershipRecord:
    """Any handover step → owner=<from>: the failure landing. The caller has
    already torn down whatever the to-world partially activated; the record
    lands settled on the old owner — a safe single-owner state, never split."""

    def mutate(record: OwnershipRecord) -> None:
        handover = _require_in_flight(record, token)
        _note(record, "handover_abort",
              f"landed back at {handover.from_world} from step "
              f"{handover.step}: {reason}")
        record.owner = handover.from_world
        record.handover = None

    return _transition(mutate)


def release(reason: str) -> OwnershipRecord:
    """owner=spectra → released: THE PANIC HANDLE. One atomic
    step, unlike the two-step handover — there is no new writer coming up to
    verify, so there is nothing to gate on. Refuses mid-handover (every
    transition in this module requires a settled owner first); a genuinely
    stuck handover self-heals via recover_stale_handover after
    HANDOVER_STALE_S and the press can be repeated once it lands. Idempotent:
    pressing it again while already released just notes the repeat press —
    the owner's press is his consent and a panic handle must never error on
    a second press. Refused while the record names `engine`: the lights are
    not this process's to let go of.

    The record lands at `released` the instant this returns — the
    writes_allowed() gate is shed before any device-class cleanup runs (see
    spectra/services/release.py). A failed device-class stop afterward is
    logged but never re-opens the write gate; released is the safe landing
    regardless of whether every device actually heard the message."""
    def mutate(record: OwnershipRecord) -> None:
        if record.owner == HANDING_OVER:
            raise OwnershipError(
                "cannot release mid-handover — wait for it to settle "
                "(or recover a stale one) and press again")
        if record.owner == ENGINE:
            raise OwnershipError(
                "cannot release: the new engine holds the lights — switch "
                "back to Disco Lights first")
        if record.owner == RELEASED:
            _note(record, "release_repeat", f"already released: {reason}")
            return
        _note(record, "released", f"{record.owner} → released: {reason}")
        record.owner = RELEASED

    return _transition(mutate)


def recover_stale_handover(max_age_s: float = HANDOVER_STALE_S) -> bool:
    """Land a crash-orphaned handover back at its from-world. Age-gated:
    a young handing-over record may be a live orchestrator in another
    process — never fight it. Called at startup; while the orphan persists
    the write gate refuses (dark but safe), so landing it restores the old
    owner's room. Returns True if a landing happened."""
    with _Locked():
        record = load()
        if record.owner != HANDING_OVER or record.handover is None:
            return False
        age = time.time() - record.handover.started_at
        if age < max_age_s:
            return False
        logger.critical(
            "light ownership: stale handover (%s → %s, step=%s, %.0fs old) — "
            "landing back at %s", record.handover.from_world,
            record.handover.to_world, record.handover.step, age,
            record.handover.from_world)
        _note(record, "handover_recovered",
              f"stale ({age:.0f}s) at step {record.handover.step}; landed at "
              f"{record.handover.from_world}")
        record.owner = record.handover.from_world
        record.handover = None
        _save(record)
        return True
