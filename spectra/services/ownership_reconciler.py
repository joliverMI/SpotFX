"""Continuous record-vs-reality reconciler — SPECTRA side (report gate e3,
two-writers incident 2026-08-13, owner-ruled prevention build).

The 2026-08-13 root cause (report §(b)): the ownership RECORD said spectra
owned for ~28 minutes while a resurrected external LedFX painted the room
too, and nothing ever checked the anti-condition — not spot-effects (it
correctly shed writes and stayed silent about it), not SPECTRA (she
correctly kept painting and had no reason to look outward), not the fleet's
minute-cadence alert-only watch (it never encoded the check). The record was
proven true at handover time, then trusted forever.

This is the owner-of-record's OWN process periodically asserting the
ANTI-state instead of its own health, exactly as the report specifies:
while the record says spectra owns, this must hold —

  none of SPECTRA's own WLED devices report a realtime source at an address
  that is not this host. WLED carries `live` (realtime override active) and
  `lip` (the IP that last sent it) UNDER `json/info` ONLY — never under
  `json/state` (`fx/VENDOR.md` #8, verified against real devices
  2026-08-14). `live` from an address that isn't this host's is a second
  writer, whatever renders it.

WHAT IT CATCHES, SAID PLAINLY, AND WHAT IT STILL MISSES (HOUS-372-18): this
is an ADDRESS check, so it catches a second writer on ANOTHER MACHINE —
another computer on his network painting a strip, whatever program it is.
It does NOT catch a second program on SPECTRA's own computer: that program
sends from this same host, so the fixture reports this host's own address
in `lip` and the read is indistinguishable from SPECTRA's own stream. The
2026-08-13 incident's own second writer was exactly that — a separate LedFX
on this machine — so THE CHECK WOULD NOT HAVE CAUGHT THAT NIGHT. Earlier
notes in this repository said it "catches any rogue process painting a
strip"; that was wrong and is corrected here and in
`docs/agents/devices-and-ownership.md`. Catching a same-host writer needs a
different instrument (who holds the output socket, or who is running),
which nothing here attempts.

IT NEVER CHANGES A LIGHT (the Admiral, HOUS-372-18: *"Repair it: it warns,
and never changes a light"*). There is no escalation path, armed or
otherwise — the `SPECTRA_RECONCILER_ESCALATE=1` knob that once dropped the
room to `released` on a sustained violation is REMOVED, not merely
defaulted off, because releasing the room is itself a change to every light
in it. This module reads, and raises a warning where he can see it. Every
read is a GET; nothing here ever POSTs to a fixture, and nothing here calls
`release_room`, the handover, or the house seam.

SIX READS A PASS, and why (House's own open point, HOUS-372-18, decided by
DJ; raised from three to six by House's own measurement, HOUS-372-19): with
two programs drawing at once `lip` follows whichever packet arrived last,
so a single read can legitimately show SPECTRA's own address while somebody
else is painting too. Each pass therefore reads every fixture
`READS_PER_PASS` times, round-robin with `READ_SPACING_S` between rounds,
and counts a foreign address if ANY of those reads shows one while `live`
is true. House drove this engine on a fake clock for 36 simulated hours
against two unsynchronised streams: at three reads and 30/25 packets a
second a warning was up only 52% of the time; at six reads, with the
clearing rule below, 100%.

WHAT A PASS COSTS, and what bounds it. Six rounds spend
`READ_SPACING_S * (READS_PER_PASS - 1)` = 2.0 s of deliberate waiting plus
the reads themselves; House measured a three-read pass over his five real
WLEDs at 1.3 s (0.8 s of which was that spacing), so six reads is about 3 s
of wall time on the worker thread — House then measured the six-read pass
itself at 3.0 s, confirming that — once every `TICK_S` = 30 s. A fixture
that did not answer a round is dropped from the remaining rounds of that
pass, which is what keeps the worst case bounded: it cannot be painting
anything, and a silent fixture costs up to ~1 s a read (see `wled_offloop`)
so it is asked ONCE, not six times. The outer `wled_offloop.run` budget is
a guard above all of that, never the figure that decides whether a fixture
answered.

THREE PASSES TO NAME IT, THREE CLEAN ONES TO DROP IT (House's second open
point, HOUS-372-18, tightened by HOUS-372-19 and HOUS-372-20). A finding
ripens exactly as the dark-light watch's does — `WARN_AFTER_S` = 60 s
across at least `MIN_BAD_PASSES` = 3 consecutive passes — so a real second
writer is NAMED on its third pass and a single noisy read never raises
anything. Dropping one is deliberately slower and asymmetric:
`CLEAR_AFTER_CLEAN_PASSES` = 3 passes IN A ROW that read the fixture and
found only this host. ONE CLEAN PASS IS NOT ENOUGH, and that asymmetry is the
whole point: every read of a pass can land on SPECTRA's own packets by
chance, and clearing on one of those made a named warning vanish and then
need three more passes to come back — House measured it up only 67% of the
time at 30/30 packets a second, with a first warning as late as 156 s.
HyperHDR's tail after a lend still never warns: it does not survive three
passes with a finding, let alone sixty seconds of them. An UNREAD pass is
neither clean nor a finding and touches neither counter.

THE PASS COUNTS ARE THE PROMISE; THE SECONDS ARE NOT (HOUS-372-20). Three
passes is NOT exactly 90 s, and this module no longer publishes 90 as a
worst case. `run_supervised` sleeps `TICK_S` AFTER each pass, so passes
land `TICK_S` plus the pass's own cost apart — House measured a six-read
pass over his five WLEDs at 3.0 s, making three passes about 99 s. What
goes out on the status payload is therefore `name_within_passes` /
`clear_within_passes` (exact, enforced, and pinned by a test that counts
the passes the engine really takes), `pass_sleep_s`, the measured
`last_pass.took_s`, and a hedged phrase — "about a minute and a half (3
passes)" — so a reader can compute the real cadence instead of trusting a
constant that was wrong by 9 s.

A NEW EPISODE AFTER A GAP (HOUS-372-19, corrected by HOUS-372-20). A
fixture that has not been READ AT ALL — clean or found — for longer than
`EPISODE_GAP_S` (5 minutes, about nine real passes) starts a FRESH episode
rather than continuing the old one: a fresh minute to ripen, and a
`seen_for_s` that measures this episode only. Without it, a light found
once, unpowered for eight hours and found again carried "seen for 28860s" —
a claim about hours in which nobody could read it. The old episode ends
with its own line when it was already named, worded as an ENDED episode
rather than a second writer GONE, because nothing here says the other
program left; `episodes` counts them.

MEASURED FROM THE LAST READ, NOT THE LAST FINDING, and that distinction is
the whole of HOUS-372-20's fault. The bar used to be three pass intervals
measured from the last finding — so at a real 33 s a pass, two CLEAN passes
plus the next finding added up to a 99 s "gap", ended an episode the
clean-pass rule had just deliberately held, and logged "second writer GONE
... it went unread for 99s" about a light that had been read clean twice.
A clean pass is a read; it is the OPPOSITE of unread. It now stamps
`last_read_wall` exactly as a finding does, an unread pass leaves that
stamp alone, and the bar sits five minutes out so a couple of missed reads
can never end a warning.

WHAT IT DOES NOT CLAIM, deliberately:
  * A LENT TV STRIP IS NOT A VIOLATION. While `house_fixtures.lend_reasons()`
    names a fixture — the TV strip handed to Hyperion/HyperHDR because TV
    Music is off or a media source is playing, or any fixture carrying an
    explicit `lent_to` override — the room's own record says somebody else
    may paint it, so a foreign address there is the arrangement working.
    The same strip NOT lent and showing a foreign address IS named: that is
    HyperHDR drawing over SPECTRA's stream, which is the two-writers shape.
    The strip the voice overlay is currently borrowing back
    (`house_voice.borrowed_device()`) is skipped on the same ground — the
    hand-back is mid-flight by construction.
  * An UNREACHABLE device is skipped, not flagged. This module PROVES a
    violation; it never assumes one from a missing signal (the same posture
    as the S2 bridge degrading to neutral rather than alarming on its own
    absence), and the whole pass failing reports no violation too. An
    unread pass neither clears a warning nor advances a clean run — but
    enough of them in a row ends the episode, see above.
  * A VANISHED device — gone from `live.host.devices` entirely (a
    reconfiguration, `/rooms`, any activation that rebuilds the registry
    without it), or present with its WLED controller detached — is not a
    clean read either: SPECTRA never asked it this pass. Its standing
    claim is dropped AT ONCE, with its own honest line, rather than waited
    out as three clean passes it was never asked for (`_record_pass`'s
    `enumerated` check, mirroring `dark_fixture_watch.py`'s own "a fixture
    we have stopped streaming to is no longer a claim we make").

WHERE IT SHOWS UP (the dark-fixture watch's own terms, by House's ask):
  * `GET /spectra/api/ownership` → `second_writers` — the room bar and
    `/status` poll this every 4 s.
  * `GET /spectra/api/liveness` → `second_writers` — ADDITIVE and
    INFORMATIONAL, and deliberately NEVER part of `healthy`. The fleet's
    external checker and the systemd dead-man read that, and a restart
    cannot evict another machine's writer while it certainly WOULD darken
    the room (`spectra.service` re-activating is a visible event in his
    room, AGENTS.md's own restart hazard).
  * A CRITICAL log line when a warning is raised, a WARNING when it clears.

Module-level state, no DI seam for the state itself (the `param_watchdog.py`
/ `dark_fixture_watch.py` shape); `reset()` clears it, and
`tests/conftest.py`'s autouse `_isolated_ownership_reconciler` calls it, so
one test's finding can never ripen into a named warning inside another.
Executable proof: `tests/test_ownership_reconciler.py`, plus
`tests/test_wled_reads_off_loop.py` for the off-loop property.
"""
from __future__ import annotations

import asyncio
import logging
import socket
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Optional

from fx import light_ownership
from spectra.services import wled_offloop

logger = logging.getLogger(__name__)

#: The wall clock every stamp in this module reads. A module attribute, so
#: a test can drive passes at the REAL cadence — `TICK_S` plus the pass's
#: own cost, about 33 s in his room — without sleeping through it. That
#: seam is not cosmetic: HOUS-372-20's fault (two clean passes adding up to
#: a 99 s "gap" and ending an episode) was invisible to tests that stepped
#: exactly `TICK_S`, because 3 x 30 is 90 and 3 x 33 is 99.
clock = time.time

TICK_S = 30.0                  # matches frame_watchdog / write_plane_watchdog cadence
WARN_AFTER_S = 60.0            # dark_fixture_watch.FAULT_AFTER_S, same reasoning
MIN_BAD_PASSES = 3             # ... and its MIN_BAD_READS
READS_PER_PASS = 6             # `lip` follows the LAST packet — see the docstring
READ_SPACING_S = 0.4           # between rounds, on the worker thread
#: Clean passes IN A ROW before a finding is dropped (HOUS-372-19). One is
#: not enough: with two streams drawing at once, every read of a pass can
#: land on SPECTRA's own packets by chance.
CLEAR_AFTER_CLEAN_PASSES = 3
#: How long a fixture must go WITHOUT BEING READ AT ALL before the next
#: finding starts a fresh episode rather than continuing the old one — see
#: `_mark`. Measured from the last pass that READ the light, clean or
#: found, never from the last finding (HOUS-372-20: measured from the last
#: finding at 3 pass intervals, two clean passes plus a finding made a 99 s
#: "gap" and ended an episode the clean-pass rule had just held). Five
#: minutes is about nine real passes, so a couple of missed reads can never
#: end a warning.
EPISODE_GAP_S = 300.0
RECENT_EVENTS = 50

#: Addresses that are never a second writer whatever host this is: unset and
#: loopback. This host's OWN addresses are added per pass — see
#: `_own_addresses`.
_OWN_ADDRESSES = {None, "", "127.0.0.1", "localhost", "::1", "0.0.0.0"}


def _source_address_for(address: Optional[str]) -> Optional[str]:
    """The address THIS host sends from when it talks to `address` — the
    answer a fixture there would see in its own `lip`. `get_local_ip()`
    answers only for the default route, and this machine has more than one
    way out (a tailscale interface beside the LAN), so a fixture reached
    over a different interface would otherwise read SPECTRA's own stream as
    a stranger's and raise a CRITICAL over a working room. A connected UDP
    socket sends no packet: this is a routing-table lookup, plus a name
    lookup when the fixture is named rather than numbered (which is why it
    runs on the worker thread with the reads)."""
    if not address:
        return None
    host = str(address).split("/")[0]
    if host.count(":") == 1:                   # host:port, never an IPv6
        host = host.split(":")[0]
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect((host, 80))
            return sock.getsockname()[0]
    except OSError:
        return None


def _own_addresses(local_ip: str, fixture_addresses) -> set:
    """Every address that counts as SPECTRA herself this pass."""
    own = set(_OWN_ADDRESSES)
    own.add(local_ip)
    for address in fixture_addresses:
        source = _source_address_for(address)
        if source:
            own.add(source)
    return own


@dataclass
class Finding:
    """One fixture that answered `live` from an address that is not this
    host's, this pass."""
    device_id: str
    name: str
    address: Optional[str]
    lip: str
    saw: int                   # reads that showed it
    of_reads: int              # reads it answered

    @property
    def reason(self) -> str:
        return (f"live=true lip={self.lip} on {self.saw} of {self.of_reads} "
                f"read(s) of json/info")

    @property
    def why(self) -> str:
        where = self.address or "its address"
        return (f"{self.name} at {where} reports realtime data arriving from "
                f"{self.lip}, which is not this host — a second writer is "
                f"painting it while the record says Disco Lights owns the room")


@dataclass
class ReconcileResult:
    """One pass. `reasons` is kept as the sentence list it has always been;
    `findings` carries the same thing structured, and `skipped`/`unchecked`
    say what the pass did NOT claim about."""
    violated: bool
    reasons: list[str] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)
    skipped: dict[str, str] = field(default_factory=dict)
    unchecked: list[str] = field(default_factory=list)
    checked: int = 0
    #: Device ids this pass actually walked — checked ∪ unchecked ∪
    #: skipped. A standing suspect outside this set wasn't read clean, it
    #: is gone from the room's own devices (or its WLED controller
    #: detached) and must be dropped at once, not waited out; see
    #: `_record_pass`.
    enumerated: set[str] = field(default_factory=set)
    #: What the read itself cost, in seconds. Published so the cadence can
    #: be READ rather than assumed: passes come `TICK_S` + this apart, which
    #: is how 3 passes is a little over 90 s in his room, not exactly 90.
    took_s: float = 0.0
    #: Why this pass asserted nothing at all (SPECTRA does not own the room,
    #: the live stack is down, there is no WLED to ask). A gated pass is not
    #: evidence that a second writer left: every standing claim is DROPPED,
    #: with a line saying what took it away, rather than cleared as "gone".
    gate: Optional[str] = None


@dataclass
class Suspicion:
    """One fixture currently showing a foreign realtime address, and for how
    long. Becomes a WARNING (named on every surface) once it has held for
    WARN_AFTER_S across at least MIN_BAD_PASSES consecutive passes."""
    device_id: str
    name: str
    address: Optional[str]
    lip: str
    why: str
    reason: str
    first_bad_wall: float
    last_bad_wall: float
    #: The last pass that READ this fixture — clean or found. The episode
    #: gap is measured from here, never from `last_bad_wall`: a clean pass
    #: is a read, and a light being read clean is the opposite of unread.
    #: An unread pass, and a pass that did not enumerate it, leave it alone.
    last_read_wall: float = 0.0
    passes: int = 1
    warned_wall: Optional[float] = None
    #: Consecutive passes that READ this fixture and found only this host.
    #: An unread pass is neither clean nor a finding and does not touch it.
    clean_passes: int = 0
    #: Episodes this fixture has had, counting the current one. A gap longer
    #: than EPISODE_GAP_S starts a new one; `seen_for_s` then measures the
    #: CURRENT episode, never the hours nobody could read the light.
    episodes: int = 1

    @property
    def seen_for_s(self) -> float:
        return self.last_bad_wall - self.first_bad_wall

    @property
    def warned(self) -> bool:
        return self.warned_wall is not None

    def ripe(self) -> bool:
        return (self.passes >= MIN_BAD_PASSES
                and self.seen_for_s >= WARN_AFTER_S)

    def to_json(self, now: Optional[float] = None) -> dict:
        now = clock() if now is None else now
        return {
            "device_id": self.device_id,
            "name": self.name,
            "address": self.address,
            "lip": self.lip,
            "why": self.why,
            "reason": self.reason,
            "passes": self.passes,
            "last_read_age_s": round(now - self.last_read_wall, 1),
            "clean_passes": self.clean_passes,
            "episodes": self.episodes,
            "seen_for_s": round(self.seen_for_s, 1),
            "first_seen_age_s": round(now - self.first_bad_wall, 1),
            "last_seen_age_s": round(now - self.last_bad_wall, 1),
            "warned": self.warned,
            "warned_age_s": (round(now - self.warned_wall, 1)
                             if self.warned_wall is not None else None),
        }


# ── module state ───────────────────────────────────────────────────────────

_suspects: dict[str, Suspicion] = {}
#: device id -> episodes it has already had, kept across a drop so a light
#: that is painted, read clean, then painted again does not read as its own
#: first episode forever.
_episodes: dict[str, int] = {}
_events: deque = deque(maxlen=RECENT_EVENTS)
_warnings_total = 0
_last_pass: Optional[dict] = None
_last_pass_wall: Optional[float] = None


def reset() -> None:
    global _warnings_total, _last_pass, _last_pass_wall
    _suspects.clear()
    _episodes.clear()
    _events.clear()
    _warnings_total = 0
    _last_pass = None
    _last_pass_wall = None


# ── the read (off the event loop) ──────────────────────────────────────────

def _foreign_sources_blocking(devices: list[tuple[str, str, object]],
                              local_ip: str) -> tuple[list[tuple], list[str]]:
    """The pass itself, ON ONE WORKER THREAD (HOUS-372-15). Each
    `get_info()` is a blocking `requests.get` wearing an `async def`, and a
    silent fixture costs up to ~1 s of it; they are asked one after another,
    so five silent lights spent 2.51 s here. Off the loop that is only wall
    time — on it, it was every timer, every WebSocket frame and every
    trigger tick in this process. ONE hop for the whole pass rather than one
    per fixture: a 30 s cadence has no use for the concurrency, and the
    shared pool is also what `live_host.read_emission` and the dark-fixture
    watch sweep run in.

    READS `json/info` (HOUS-372-18) — `live`/`lip` are reported there and
    nowhere else. Round-robin so each fixture's reads are genuinely spaced
    apart; a fixture that fails a round is dropped from the rest of THIS
    pass (it cannot be painting anything, and a silent light costs a full
    timeout every time it is asked).

    Returns `(findings, unchecked)` as plain tuples — no SPECTRA objects
    cross the thread boundary, only data."""
    seen: dict[str, dict] = {did: {"name": name, "answered": 0, "lips": []}
                             for did, name, _ in devices}
    own = _own_addresses(local_ip,
                         [getattr(wled, "ip_address", None)
                          for _, _, wled in devices])
    pending = list(devices)
    for round_index in range(READS_PER_PASS):
        if not pending:
            break
        if round_index:
            time.sleep(READ_SPACING_S)
        still: list[tuple[str, str, object]] = []
        for device_id, name, wled in pending:
            try:
                info = asyncio.run(wled.get_info())
            except Exception as exc:                    # noqa: BLE001
                logger.debug("reconciler: WLED %s did not answer json/info "
                             "(%r) — not asking it again this pass",
                             device_id, exc)
                continue
            still.append((device_id, name, wled))
            if not isinstance(info, dict):
                continue
            seen[device_id]["answered"] += 1
            lip = info.get("lip")
            if info.get("live") and lip not in own:
                seen[device_id]["lips"].append(str(lip))
        pending = still

    findings: list[tuple] = []
    unchecked: list[str] = []
    for device_id, name, _ in devices:
        record = seen[device_id]
        if not record["answered"]:
            unchecked.append(device_id)
            continue
        if not record["lips"]:
            continue
        # The address of the last read that showed one — whoever is still
        # there is the one worth naming.
        findings.append((device_id, name, record["lips"][-1],
                         len(record["lips"]), record["answered"]))
    return findings, unchecked


def _device_name(device, device_id: str) -> str:
    cfg = getattr(device, "_config", None) or {}
    return cfg.get("name") or getattr(device, "name", device_id) or device_id


def _device_address(device) -> Optional[str]:
    cfg = getattr(device, "_config", None) or {}
    wled = getattr(device, "wled", None)
    return (getattr(device, "_destination", None)
            or cfg.get("ip_address")
            or getattr(wled, "ip_address", None))


def lent_fixtures() -> dict[str, str]:
    """device id -> why this pass must not claim anything about it. The
    room's own record of a fixture somebody else may paint: every lend
    `house_fixtures.lend_reasons()` names (the TV strip handed to
    Hyperion/HyperHDR, or any explicit `lent_to` override) plus the strip
    the voice overlay is borrowing back. Never raises — a house seam that
    cannot be read means no lend is known, which only makes the check
    stricter, and a strict check warns rather than writing."""
    out: dict[str, str] = {}
    try:
        from spectra.services import house_fixtures
        for device_id, reason in house_fixtures.lend_reasons().items():
            out[str(device_id)] = f"lent — {reason}"
    except Exception as exc:                            # noqa: BLE001
        logger.debug("reconciler: the lend map could not be read (%r)", exc)
    try:
        from spectra.services import house_voice
        borrowed = house_voice.borrowed_device()
        if borrowed:
            out[str(borrowed)] = ("borrowed back by the voice overlay — the "
                                  "hand-back to Hyperion/HyperHDR is in flight")
    except Exception as exc:                            # noqa: BLE001
        logger.debug("reconciler: the voice borrow could not be read (%r)",
                     exc)
    return out


async def _foreign_wled_sources() -> ReconcileResult:
    """SPECTRA's own WLED devices that report a realtime source she didn't
    open (`json/info`'s `live` + `lip`). An unreachable device can't be
    painting anything, so it is listed as unchecked, not flagged.

    THE READ ITSELF IS OFF THE EVENT LOOP (HOUS-372-15, 2026-12-26) — see
    `_foreign_sources_blocking` and `spectra/services/wled_offloop.py`. The
    device list and the lend map are snapshotted HERE, on the loop, because
    `host.devices` is rebuilt by an activation and must not be walked from
    another thread, and the house seam's state is the loop's too."""
    from fx.utils import get_local_ip
    from spectra.services.live_host import live

    if live.host is None:
        return ReconcileResult(violated=False, gate="the live stack is down")
    lent = lent_fixtures()
    devices: list[tuple[str, str, object]] = []
    addresses: dict[str, Optional[str]] = {}
    skipped: dict[str, str] = {}
    for device in list(live.host.devices.values()):
        device_id = str(getattr(device, "id", "?"))
        if getattr(device, "wled", None) is None:
            continue
        if device_id in lent:
            skipped[device_id] = lent[device_id]
            continue
        devices.append((device_id, _device_name(device, device_id),
                        device.wled))
        addresses[device_id] = _device_address(device)
    # Every id this pass could even consider: devices it will read plus
    # devices it skipped as lent/borrowed. A standing suspect outside this
    # set wasn't read clean — it is gone from `live.host.devices`, or its
    # WLED controller detached — see `_record_pass`.
    enumerated = set(skipped) | {device_id for device_id, _, _ in devices}
    if not devices:
        return ReconcileResult(
            violated=False, skipped=skipped, enumerated=enumerated,
            gate=("every WLED is lent or borrowed" if skipped
                  else "no WLED to ask"))
    local_ip = get_local_ip()
    # A guard against a hung call, never the budget that decides whether a
    # fixture answered (that is the transport's own 0.5 s) — every fixture
    # may be asked READS_PER_PASS times, with the spacing between rounds.
    budget_s = (wled_offloop.BUDGET_S * len(devices) * READS_PER_PASS
                + READ_SPACING_S * READS_PER_PASS + 1.0)
    started = time.monotonic()
    try:
        raw, unchecked = await wled_offloop.run(
            _foreign_sources_blocking, devices, local_ip, timeout_s=budget_s)
    except Exception as exc:                            # noqa: BLE001
        # Same posture as a single unreachable fixture: this module PROVES
        # a violation, it never assumes one from a read it could not take.
        logger.warning("reconciler: the WLED pass could not be taken (%r) — "
                       "reporting no violation", exc)
        return ReconcileResult(violated=False, skipped=skipped,
                               unchecked=[d for d, _, _ in devices],
                               enumerated=enumerated,
                               took_s=time.monotonic() - started)
    findings = [Finding(device_id=device_id, name=name,
                        address=addresses.get(device_id), lip=lip,
                        saw=saw, of_reads=of_reads)
                for device_id, name, lip, saw, of_reads in raw]
    return ReconcileResult(
        violated=bool(findings),
        reasons=(["foreign realtime source on WLED(s): "
                  + ", ".join(f"{f.device_id} (lip={f.lip})" for f in findings)]
                 if findings else []),
        findings=findings,
        skipped=skipped,
        unchecked=unchecked,
        checked=len(devices) - len(unchecked),
        enumerated=enumerated,
        took_s=time.monotonic() - started)


async def check() -> ReconcileResult:
    """The anti-state assertion. Vacuously fine whenever the record doesn't
    say spectra owns — callers only need to tick while she does, but this is
    safe to call any time. READS ONLY: every path from here is a GET."""
    record = light_ownership.load()
    if record.owner != light_ownership.SPECTRA:
        return ReconcileResult(violated=False,
                               gate="Disco Lights does not own the room")
    return await _foreign_wled_sources()


# ── ripening, clearing, and the lines he reads ─────────────────────────────

def _mark(finding: Finding, now: float) -> None:
    global _warnings_total
    suspect = _suspects.get(finding.device_id)
    if suspect is not None and now - suspect.last_read_wall > EPISODE_GAP_S:
        # A NEW EPISODE (HOUS-372-19): this fixture has not been READ for
        # longer than EPISODE_GAP_S, so the passes between then and now
        # could not reach it at all. Continuing the old episode would claim
        # "painted from another address for 8 hours" over hours nobody
        # could see — House's own 28860 s. The old episode ends here (with
        # its line, if it was named) and this finding starts a fresh one: a
        # fresh minute to ripen, and a `seen_for_s` that leaves the gap out.
        #
        # MEASURED FROM THE LAST READ, NOT THE LAST FINDING (HOUS-372-20).
        # Real passes come a little over TICK_S apart (the sleep plus the
        # pass itself — House measured 3.0 s over his five lights), so at
        # the old 3-pass-interval bar two CLEAN passes and then a finding
        # added up to a 99 s "gap" and ended an episode the clean-pass rule
        # had just deliberately held — and said "it went unread" about a
        # light that had been read twice.
        suspect = _end_episode(suspect, now)
    if suspect is None:
        _suspects[finding.device_id] = suspect = Suspicion(
            device_id=finding.device_id, name=finding.name,
            address=finding.address, lip=finding.lip, why=finding.why,
            reason=finding.reason, first_bad_wall=now, last_bad_wall=now,
            last_read_wall=now,
            episodes=_episodes_so_far(finding.device_id))
    else:
        # The clock does NOT restart when the foreign ADDRESS changes: the
        # claim is "somebody who is not this host has been painting this
        # fixture continuously for X", which stays true across a change in
        # who. The currently-reported address is simply the latest pass's.
        suspect.name, suspect.address = finding.name, finding.address
        suspect.lip, suspect.why = finding.lip, finding.why
        suspect.reason = finding.reason
        suspect.last_bad_wall = now
        suspect.passes += 1
    # Found again: whatever clean run it had is over, not banked. A finding
    # is also a READ, so it stamps the episode clock.
    suspect.clean_passes = 0
    suspect.last_read_wall = now
    if suspect.warned or not suspect.ripe():
        return
    suspect.warned_wall = now
    _warnings_total += 1
    _events.append({"at_wall_ms": int(now * 1000), "event": "raised",
                    "device_id": suspect.device_id, "name": suspect.name,
                    "lip": suspect.lip, "why": suspect.why,
                    "reason": suspect.reason,
                    "seen_for_s": round(suspect.seen_for_s, 1)})
    logger.critical(
        "SECOND WRITER: %s — %s (%s). The record says SPECTRA owns the room "
        "and this fixture has been reporting that address for %.0fs. "
        "NOTHING is being written to fix this, and nothing here will "
        "release the room: see GET /spectra/api/ownership → second_writers.",
        suspect.device_id, suspect.why, suspect.reason, suspect.seen_for_s)


def _episodes_so_far(device_id: str) -> int:
    return _episodes.get(device_id, 0) + 1


def _end_episode(suspect: Suspicion, now: float) -> None:
    """Close an episode a long gap with no READ AT ALL has made stale,
    keeping its count, and return None so the caller starts a fresh one.

    NOT a clear, and deliberately not worded as one (HOUS-372-20): nothing
    here says the second writer went away — we simply could not see this
    fixture for long enough that the old episode's clock would be a claim
    about time nobody measured. `_clear`'s own "GONE" headline would be a
    lie here, so this path names itself."""
    _episodes[suspect.device_id] = suspect.episodes
    gap_s = now - suspect.last_read_wall
    _clear(suspect.device_id, now,
           f"it could not be read at all for {gap_s:.0f}s "
           f"({gap_s / TICK_S:.0f}+ passes), so that episode's clock is no "
           f"longer a claim anyone measured — this finding starts a fresh "
           f"episode, with a fresh minute to earn its name",
           event="episode-ended",
           headline="second writer episode ENDED (not cleared — the light "
                    "could not be read)")
    return None


def _clear(device_id: str, now: float, how: str, *,
           event: str = "cleared",
           headline: str = "second writer GONE") -> None:
    """Drop a standing claim. `event`/`headline` are overridden by
    `_end_episode` alone: every other caller here really is saying the
    second writer is no longer being seen, and "GONE" is true of those."""
    suspect = _suspects.pop(device_id, None)
    if suspect is None:
        return
    _episodes[device_id] = suspect.episodes
    if not suspect.warned:
        return
    _events.append({"at_wall_ms": int(now * 1000), "event": event,
                    "device_id": device_id, "name": suspect.name,
                    "lip": suspect.lip, "how": how,
                    "seen_for_s": round(suspect.seen_for_s, 1)})
    logger.warning(
        "%s: %s (%s) — %s after %.0fs",
        headline, suspect.name, device_id, how, suspect.seen_for_s)


def _record_pass(result: ReconcileResult, now: float) -> None:
    """Ripen or clear every standing suspicion against this pass, and keep
    the pass itself for the status surface."""
    global _last_pass, _last_pass_wall
    found = {f.device_id: f for f in result.findings}
    for finding in result.findings:
        _mark(finding, now)
    # A device outside this pass's own enumeration wasn't read clean — it
    # is gone from `live.host.devices`, or its WLED controller detached —
    # so it is dropped AT ONCE, before the clean-pass hysteresis below is
    # even consulted (dark_fixture_watch's own "a fixture we have stopped
    # streaming to is no longer a claim we make").
    for device_id in [d for d in _suspects if d not in result.enumerated]:
        _clear(device_id, now,
               "it is no longer a fixture Disco Lights can ask — gone from the "
               "room's devices, or its WLED controller detached")
    # A fixture this pass could not read is NOT evidence it stopped: the
    # suspicion stands untouched, clock and all (dark_fixture_watch's own
    # "an unknown reading never clears a named fault").
    unknown = set(result.unchecked)
    clearing: dict[str, int] = {}
    for device_id in [d for d in _suspects if d not in found]:
        if device_id in unknown:
            continue
        if device_id in result.skipped:
            # Not hysteresis's business: the room's own record now says
            # somebody else may paint this fixture, so the claim is dropped
            # at once rather than waited out.
            _clear(device_id, now, f"it is no longer ours to claim — "
                                   f"{result.skipped[device_id]}")
            continue
        # ONE CLEAN PASS IS NOT ENOUGH (HOUS-372-19). With two streams
        # drawing at once, every read of a pass can land on SPECTRA's own
        # packets by chance — House measured a named warning vanishing on
        # 33% of hours at 30/30 packets a second, then needing three passes
        # to come back. A finding is dropped only after
        # CLEAR_AFTER_CLEAN_PASSES clean passes IN A ROW, and an
        # un-ripened one is reset the same way, so "named within 90s" holds.
        suspect = _suspects[device_id]
        # A clean pass IS a read — it is the opposite of unread — so it
        # stamps the episode clock (HOUS-372-20).
        suspect.last_read_wall = now
        suspect.clean_passes += 1
        if suspect.clean_passes >= CLEAR_AFTER_CLEAN_PASSES:
            _clear(device_id, now,
                   f"it reported only this host on "
                   f"{suspect.clean_passes} passes in a row")
        else:
            clearing[device_id] = suspect.clean_passes
    _last_pass = {
        "gate": None,
        "checked": result.checked,
        "found": sorted(found),
        "skipped": dict(result.skipped),
        "unchecked": sorted(result.unchecked),
        # Standing findings that read clean THIS pass but have not yet had
        # enough clean passes in a row to be dropped: device id -> how many.
        "clearing": clearing,
        "took_s": round(result.took_s, 2),
    }
    _last_pass_wall = now


def _about(passes: int) -> str:
    """The time `passes` passes take, said the way the help text says it —
    a phrase, not a number nobody can hold the engine to. The pass's own
    cost rides on top of each sleep, so this deliberately rounds UP and
    hedges rather than publishing `TICK_S * passes` as a ceiling."""
    took = (_last_pass or {}).get("took_s") or 0.0
    seconds = passes * (TICK_S + took)
    if seconds < 90:
        return f"about {seconds / 60:.1f} minutes ({passes} passes)"
    if seconds < 150:
        return f"about a minute and a half ({passes} passes)"
    return f"about {seconds / 60:.0f} minutes ({passes} passes)"


def warnings() -> list[Suspicion]:
    return [s for s in _suspects.values() if s.warned]


def summary() -> str:
    ripe = sorted(warnings(), key=lambda s: s.name)
    last = _last_pass or {}
    pending = sorted(s.device_id for s in _suspects.values() if not s.warned)
    clearing = last.get("clearing") or {}
    clauses = []
    if pending:
        clauses.append(f"{len(pending)} reporting another address, not yet "
                       f"named ({', '.join(pending)})")
    if clearing:
        clauses.append(
            f"{len(clearing)} on the way out ("
            + ", ".join(f"{did} clean {n} of {CLEAR_AFTER_CLEAN_PASSES} "
                        f"passes in a row"
                        for did, n in sorted(clearing.items())) + ")")
    if last.get("unchecked"):
        clauses.append(f"{len(last['unchecked'])} unchecked this pass "
                       f"({', '.join(last['unchecked'])})")
    if last.get("skipped"):
        clauses.append(f"{len(last['skipped'])} lent or borrowed, not ours "
                       f"to claim ({', '.join(sorted(last['skipped']))})")
    if ripe:
        named = (f"{len(ripe)} fixture(s) painted from another address while "
                 f"Disco Lights owns the room: "
                 + "; ".join(f"{s.name} ({s.why})" for s in ripe))
        return "; ".join([named, *clauses])
    if _last_pass is None:
        return "not checked yet"
    if last.get("gate"):
        return f"standing down — {last['gate']}"
    return ", ".join(
        [f"{last.get('checked', 0)} fixture(s) report only this host",
         *clauses])


def status() -> dict:
    """Full shape for GET /spectra/api/ownership. INFORMATIONAL — no caller
    may fold this into `healthy`, see the module docstring."""
    now = clock()
    ripe = sorted(warnings(), key=lambda s: s.name)
    watching = sorted((s for s in _suspects.values() if not s.warned),
                      key=lambda s: s.name)
    return {
        "warnings": [s.to_json(now) for s in ripe],
        "warning_count": len(ripe),
        "watching": [s.to_json(now) for s in watching],
        "warnings_total": _warnings_total,
        "recent": list(_events)[-10:],
        "last_pass": _last_pass,
        "last_pass_age_s": (round(now - _last_pass_wall, 1)
                            if _last_pass_wall is not None else None),
        "tick_s": TICK_S,
        "warn_after_s": WARN_AFTER_S,
        "min_bad_passes": MIN_BAD_PASSES,
        "reads_per_pass": READS_PER_PASS,
        "read_spacing_s": READ_SPACING_S,
        "clear_after_clean_passes": CLEAR_AFTER_CLEAN_PASSES,
        "episode_gap_s": EPISODE_GAP_S,
        # WHAT THE SURFACES STATE, in one place. The PASS COUNTS are exact
        # and enforced; the TIME is not, and is no longer published as a
        # second-precise worst case (HOUS-372-20). `run_supervised` sleeps
        # TICK_S AFTER each pass, so passes come TICK_S + the pass's own
        # cost apart — House measured 3.0 s over his five real WLEDs, which
        # makes three passes about 99 s, not 90. `last_pass.took_s` is the
        # measured half of that, so a reader can compute the real cadence
        # instead of trusting a constant.
        "name_within_passes": MIN_BAD_PASSES,
        "clear_within_passes": CLEAR_AFTER_CLEAN_PASSES,
        "pass_sleep_s": TICK_S,
        "name_within": _about(MIN_BAD_PASSES),
        "clear_within": _about(CLEAR_AFTER_CLEAN_PASSES),
        "summary": summary(),
    }


def liveness_summary() -> dict:
    """Compact, additive slice for GET /spectra/api/liveness. INFORMATIONAL
    ONLY — never part of `healthy`, see the module docstring."""
    now = clock()
    ripe = sorted(warnings(), key=lambda s: s.name)
    return {
        "warning_count": len(ripe),
        "warnings": [
            {"device_id": s.device_id, "name": s.name, "lip": s.lip,
             "why": s.why, "seen_for_s": round(s.seen_for_s, 1),
             "last_seen_age_s": round(now - s.last_bad_wall, 1)}
            for s in ripe],
        "watching": [s.device_id for s in _suspects.values() if not s.warned],
        "unchecked": list((_last_pass or {}).get("unchecked") or []),
        "skipped": dict((_last_pass or {}).get("skipped") or {}),
        "clearing": dict((_last_pass or {}).get("clearing") or {}),
        "last_pass_age_s": (round(now - _last_pass_wall, 1)
                            if _last_pass_wall is not None else None),
        "gate": (_last_pass or {}).get("gate"),
        "summary": summary(),
    }


# ── the task ───────────────────────────────────────────────────────────────

async def _tick() -> None:
    global _last_pass, _last_pass_wall
    result = await check()
    now = clock()
    if result.gate is not None:
        # Nothing was asserted this pass, so nothing may be concluded from
        # it. Drop every standing claim rather than leaving a warning on his
        # strip about a room SPECTRA has let go of — through _clear, so a
        # NAMED warning never vanishes without a line saying what took it
        # away (dark_fixture_watch's own rule).
        for device_id in list(_suspects):
            _clear(device_id, now, f"the check stood down — {result.gate}")
        _suspects.clear()
        _last_pass = {"gate": result.gate, "checked": 0, "found": [],
                      "skipped": dict(result.skipped), "unchecked": [],
                      "clearing": {}, "took_s": round(result.took_s, 2)}
        _last_pass_wall = now
        return
    _record_pass(result, now)


async def run_supervised() -> None:
    """Own asyncio task (the 2026-08-12 lesson: monitoring must not die with
    the monitored — same discipline as frame_watchdog.run_supervised)."""
    while True:
        try:
            await _tick()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.error("ownership reconciler tick crashed (retrying): %r", exc)
        await asyncio.sleep(TICK_S)


# ── one read of the strips, for come-back ──────────────────────────────────

async def strip_readings(addresses: dict[str, str]) -> dict[str, dict]:
    """{device id: `live`, `lm`, `lip` and `leds.fps` from its WLED's
    `json/info`}, read once, concurrently and off the event loop. It needs no
    live host: come-back reads the strips while no stack of ours is up. A
    fixture that does not answer reads `{"answered": False, "error": ...}`.
    It decides nothing; `stand_down.strips_before_come_back` says what the
    readings mean."""
    from fx.utils import WLED

    ids = sorted(addresses)
    answers = await asyncio.gather(
        *(wled_offloop.call(WLED(addresses[did]).get_info) for did in ids),
        return_exceptions=True)
    out: dict[str, dict] = {}
    for did, info in zip(ids, answers):
        if isinstance(info, BaseException) or not isinstance(info, dict):
            out[did] = {"answered": False,
                        "error": repr(info) if isinstance(info, BaseException)
                        else "json/info is not an object"}
            continue
        leds = info.get("leds")
        out[did] = {"answered": True, "live": bool(info.get("live")),
                    "lm": info.get("lm"), "lip": info.get("lip"),
                    "fps": leds.get("fps") if isinstance(leds, dict) else None}
    return out
