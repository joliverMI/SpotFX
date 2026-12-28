"""THE OWNER'S PANIC HANDLE — one press, everything lets go.

release_room() is NOT the S3 handover. Handing over swaps one writer for
another and is gated (SPECTRA_HANDOVER_ARMED) and staged (quiesce → verify →
activate → verify → commit) because a NEW writer is coming up and Hue/DDP
tolerate exactly one. Releasing has no new writer — there is nothing to
verify into existence — so it is one atomic step
(fx.light_ownership.release()) followed by best-effort device-class cleanup
and a post-cleanup verification read-back.
Not gated by SPECTRA_HANDOVER_ARMED: going TO no-writer is always safe to
allow regardless of whether the S3 takeover is armed, and a panic handle
that needs an env var first is not a panic handle. It IS refused while the
record names `engine`: those lights are not this process's to let go of.

Ordering is deliberate: the ownership record moves to `released` FIRST,
before any device is touched. The write gate (spectra/services/fx_seam's
owner dispatch) keys off the record, so the instant release() returns nothing
new can start writing — the device-class cleanup below can never race a
fresh frame. A cleanup failure is logged but never re-opens the gate;
`released` is the correct landing regardless of whether every device heard
the message (same fail-safe discipline as handover.py's abort()).

Cleanup runs on every press, regardless of what the record SAYS was
writing: the record can be wrong exactly when this button gets pressed, and
releasing is idempotent, so branching on from_world buys nothing. (Until
2026-12-24 this also released a SECOND world's virtuals — the external
LedFX program, which a rogue systemd `Wants=` once started behind the
record's back, merge-scout two-writers report 2026-08-13. That program and
its code are gone: "we don't ever use the old spotfx world or old ledfx,
only spectra".)

Per device class, RELEASED means (see fx/devices/*.py + PR body / help for
the full per-class writeup):
  WLED     realtime EXITED explicitly — {"live": false} to the JSON API
           (fx/utils.py WLED.release_realtime), not left to the per-packet
           UDP timeout byte lapsing on its own. WLED's own firmware then
           resumes whatever it was last showing on-device (its own preset/
           effect) rather than holding the final streamed frame — genuinely
           different in kind from Hue below, verified live 2026-08-14
           (spectra-release-restores-lights): the incident's stuck bulbs
           were all Hue, WLED's realtime streaming had already stopped
           cleanly on its own.
  Hue      BOTH the light itself and the session are released, in that
           order: spectra/services/release_fade.fade_and_release_hue()
           freezes the entertainment stream, bridge-fades brightness down
           to a resting level over its own `dynamics.duration`, then powers
           the light off via direct REST and READS EACH LIGHT BACK to
           confirm the off actually landed (2026-08-16 addition — see that
           module's docstring, "Off-write read-back confirmation") — see
           that module's docstring for the fidelity reasoning (matches
           legacy's ambient-mode disable FEEL, differs in kind on WHAT it
           fades toward, since release has no next scene to land on). Runs
           BEFORE device teardown below, while the stream is still
           reachable to freeze. Only then does the entertainment/streaming
           session itself STOP (action:"stop" to the bridge) — already
           explicit in the vendored driver (fx/devices/hue.py
           HueDevice.deactivate); release just calls it. Without the fade
           step, deactivate() alone stops the SESSION but never touches the
           BULB — Hue holds whatever it last streamed indefinitely, which
           is exactly the defect this file's PR fixes (all 10 Music Group +
           7 Dining/Kitchen bulbs across both bridges found stuck on
           SPECTRA's last frame, session already closed, nothing blocking
           Home Assistant but nothing telling the bulb to let go either).
  dummy    deactivated (no I/O; a no-op release, correctly).

RIVER IS TOLD, AND SHE IS TOLD AT THE FIRST MOMENT IT IS TRUE. The Hue
fade above is the step that actually lets his bulbs go, so the release
announces itself to River immediately after it —
`pretake_ping.after_release()`, the exact mirror of the pre-take
announcement `handover.run_handover` and `night_take.take_room` already
make, on the SAME endpoint and the SAME bearer with one field different
(`{"event": "released", ...}`). Her restore
of the byte-exact bulb capture then fires off a STATEMENT that SPECTRA has
let go rather than off an ambient-mode sensor she has to infer it from. It
runs whether the fade succeeded or not — she must restore either way, and a
fade that failed is the case where his room needs her most — and it is
FAIL-SOFT in the strongest sense available here: the release has already
happened, so a ping that does not land can change nothing about it. Its
outcome is carried on `ReleaseResult.release_ping` and reported by the API,
and DELIBERATELY NOT folded into `verified`/`problems`: whether the room let
go is a question about his fixtures, and whether River heard about it is a
question about her watch. Collapsing the two would make a genuinely dark
room read as an unverified release. Unconfigured (`SPECTRA_PRETAKE_URL`
unset) it sends nothing and every other step is byte-identical — the
shipped state on a host that has never heard of River.

Verification (spec gap closed 2026-08-13): a command is not proof. After
cleanup, _verify_released() reads real state back — the SPECTRA live stack
via live.active. Runs on every press, including idempotent repeats, so a device
that ignored an earlier release is still caught. release_room() always
lands the record at `released` regardless of what verification finds
(same fail-safe discipline as above) but returns whether reality was
confirmed to match, so callers can surface a loud failure instead of
reporting a clean "released".

That verification was itself incomplete until 2026-08-16
(spectra-audit-2xx-proof): it confirmed process/ownership-level state
(nothing SPECTRA-owned still active) but never the one thing this button
exists to guarantee — that
the physical Hue bulbs are actually dark. `_fade_hue_before_release()`'s
own write (`release_fade.fade_and_release_hue`) only checked the bridge's
2xx, and his bridge 2xx's a write whether or not the zigbee mesh actually
delivered it (D6, `docs/SPECTRA_SPEC.md`) — so a bulb could 2xx-accept the
off command and stay lit, and nothing here would have known. `release_fade.
fade_and_release_hue` now reads each light back after the off write and
returns any still-on light names in `still_on` (see that module's own
docstring); `release_room()` folds a non-empty `still_on` into
`ReleaseResult.problems` and forces `verified = False`, the same
"released-unverified" (HTTP 207) surface — a bulb the read-back couldn't
confirm off is reported by name, not silently absorbed into a bare
"released" claim.

The way BACK is not here — it is the normal guarded handover
(run_handover(SPECTRA, ...)), still gated and staged, still readiness-gated.
See spectra/services/handover.py's from_world==RELEASED handling.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field

from fx import light_ownership

logger = logging.getLogger(__name__)


#: What a failed cleanup step COSTS, in the sentence a person reads at 2am.
#: The default is the device-class steps' own consequence, byte-identical to
#: what this module has always logged; a step that is not a device gets its
#: own, because "this device may still be lit" is a LIE about a POST to
#: River and would send whoever read it to look at a fixture that is fine.
DEVICE_CONSEQUENCE = "this device may still be lit until its own timeout"


async def _best_effort(step, label: str,
                       consequence: str = DEVICE_CONSEQUENCE):
    """Runs `step`, swallowing any exception (logged) so a cleanup failure
    never re-opens the write gate. Returns the step's result, or None on
    failure."""
    try:
        return await step()
    except Exception:
        logger.exception("release: best-effort %s failed — released stands, "
                         "%s", label, consequence)
        return None


async def _fade_hue_before_release() -> dict:
    """The pre-release Hue fade (spectra/services/release_fade.py) — every
    live Hue device gets a bridge-side dim-to-off BEFORE the live stack
    itself tears down, so the bulb is actually let go rather than abandoned
    holding SPECTRA's last frame (see this module's docstring, Hue entry).
    Must run before _release_spectra_devices(): that call's
    SpectraSide.deactivate() stops the entertainment stream, and freezing
    it here needs a live, reachable stream to freeze. No-ops when SPECTRA
    doesn't currently own the live stack — nothing to fade."""
    from spectra.services import release_fade
    from spectra.services.live_host import live

    if not live.active or live.host is None:
        return {"devices": [], "failed": []}
    return await release_fade.fade_and_release_hue(live.host)


#: The announcement's own consequence — nothing about his room, everything
#: about whether River knows to restore it.
PING_CONSEQUENCE = ("the room IS released and River's restore watch may not "
                    "have been told")


async def _announce_release():
    """TELL RIVER THE ROOM IS HERS AGAIN — one POST, fail-soft, never a
    reason a release is anything other than a release.

    Called once from release_room(), immediately after the Hue fade, which
    is the first instant the statement is true (see this module's docstring
    and `pretake_ping.after_release`'s own). The logging lives in that
    function, beside the pre-take's own, so both edges of the room narrate
    themselves in one voice; this wrapper exists only to keep the call at
    the same `_best_effort` altitude as every other cleanup step here.

    Returns a `pretake_ping.PingResult`. The import is local for this file's
    own established reason (every step here imports what it needs inside
    itself), not because `pretake_ping` is heavy — it reaches only
    `spectra.config` and the standard library."""
    from spectra.services import pretake_ping
    return await pretake_ping.after_release()


async def _release_spectra_devices() -> None:
    """The SPECTRA-owned live stack: reuses SpectraSide.deactivate(), which
    tears down the host (deactivates every virtual, then every device — Hue
    stops its stream, WLED releases realtime, dummy is a no-op) and the
    audio hub. Same call the handover's quiesce step already makes."""
    from spectra.services.handover import SpectraSide
    await SpectraSide().deactivate()


async def _verify_released() -> tuple[bool, list[str]]:
    """Read real state back rather than trusting the cleanup calls' own
    claims (same discipline as handover.py's verify_quiesced). Runs
    unconditionally — including on an idempotent repeat press that skipped
    cleanup — so a device that never heard an earlier release is still
    caught."""
    from spectra.services.live_host import live

    problems: list[str] = []
    if live.active:
        problems.append("Disco Lights live stack still active after release")
    return (not problems, problems)


@dataclass(frozen=True)
class ReleaseResult:
    """release_room()'s full outcome. `record` ALWAYS lands `released` (see
    fx.light_ownership.release) — `verified` is whether reality was
    confirmed to match, not whether the record moved."""
    record: light_ownership.OwnershipRecord
    from_world: str
    verified: bool
    problems: list[str] = field(default_factory=list)
    #: The River announcement's own outcome (`pretake_ping.PingResult.
    #: as_dict()`), ADDITIVE AND INFORMATIONAL — never in `problems`, never
    #: able to move `verified`. EMPTY means no announcement was made at all,
    #: which today is exactly the already-released no-op press: nothing was
    #: let go, so there was nothing to announce.
    release_ping: dict = field(default_factory=dict)


async def release_room(reason: str = "owner panic release") -> ReleaseResult:
    """THE PANIC HANDLE. Idempotent and always lands `released`, or raises
    OwnershipError if a handover is genuinely mid-flight or the record names
    `engine` (see fx.light_ownership.release). Device-class cleanup is best-effort, runs
    against BOTH worlds regardless of who the record said owned (see module
    docstring), and is followed by a verification read-back."""
    from spectra.services import frame_watchdog

    from_world = light_ownership.load().owner
    # The record moves first and the stack comes down last; between the
    # two the dead-man would read the stack as split-brain.
    with frame_watchdog.letting_go(light_ownership.RELEASED):
        record = light_ownership.release(reason)

        hue_still_on: list[str] = []
        release_ping: dict = {}
        if from_world != light_ownership.RELEASED:
            # THE LIGHT SHOW LETS GO FIRST (spectra/services/show_output.py):
            # every per-fixture hold is dropped before the fade, so the room
            # lets go of its TRUE state — never a fixture the show was holding
            # dark or steady. Best-effort and synchronous: it is a dict clear.
            try:
                from spectra.services import show_output
                show_output.on_release()
            except Exception:                              # noqa: BLE001
                logger.exception("release: light show could not drop its "
                                 "holds")
            fade_result = await _best_effort(
                _fade_hue_before_release, "spectra hue release fade")
            if fade_result:
                hue_still_on = fade_result.get("still_on", [])
            # RIGHT HERE, and unconditionally: the fade is what actually lets
            # his bulbs go, so this is the first moment "released" is a true
            # statement — and a fade that FAILED is the case where River's
            # restore matters most, so its outcome must not gate the telling.
            ping = await _best_effort(_announce_release, "river release ping",
                                      PING_CONSEQUENCE)
            if ping is not None:
                release_ping = ping.as_dict()
            await _best_effort(_release_spectra_devices, "spectra live stack")

    verified, problems = await _verify_released()
    if hue_still_on:
        # A command is not proof (module docstring): the fade's own
        # read-back found bulbs that didn't confirm off, so this can't be
        # reported as a clean "released" even though every process-level
        # check above passed.
        verified = False
        problems = problems + [
            "Hue light(s) not confirmed off after release: "
            + ", ".join(hue_still_on)]
    if verified:
        logger.warning("release: room released to Home Assistant (was %s): %s",
                       from_world, reason)
    else:
        logger.critical(
            "release: VERIFICATION FAILED after release (was %s): %s — "
            "record says released but reality may not match: %s",
            from_world, reason, "; ".join(problems))
    return ReleaseResult(record=record, from_world=from_world,
                         verified=verified, problems=problems,
                         release_ping=release_ping)
