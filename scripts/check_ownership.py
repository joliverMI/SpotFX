"""Executable spec for SPECTRA S3 — light ownership and the safe handover.

The binding invariants (Admiral's architecture decision + design report
§2.6): exactly one owner at any instant BY CONSTRUCTION, never two writers;
enforcement in the write paths, not convention; a failed handover lands in a
safe single-owner state, never split; with ownership anywhere but SPECTRA
nothing in SPECTRA touches a device or audio input.

SPECTRA IS THE ONLY REAL WORLD (the Admiral, 2026-12-24: "we don't ever use
the old spotfx world or old ledfx, only spectra"), so the second world these
proofs hand the room back and forth with is DECLARED BY THIS SPEC (see
OTHER_WORLD below). The machinery is unchanged; what is gone is the shipped
`spot-effects` side and its HTTP write plane to the separate LedFX program.

Sections:
  1. the shipped default (missing record = released, nobody writes)
  2. the one-owner-by-construction grant matrix over every state
  3. transition legality (the two-step cannot be skipped or raced)
  4. activation grants and the quiesce gate
  5. durability, history, corrupt-record fail-safe
  6. crash-orphaned handover recovery
  7. (retired with the separate LedFX program — see the section itself)
  8. SPECTRA's seam refuses mid-handover and under another world's
     ownership
  9. the device layer refuses non-dummy devices without a live grant
 10. the orchestrator's failure landings (lying quiesce; activation failure)
 11. the readiness gate (order-8): missing/empty/unusable fx-live config
     REFUSES before the old owner is quiesced — room untouched, refusal
     names the seeder command
 12. the panic release (fx.light_ownership.RELEASED): a third settled state,
     one atomic step (no two-step — no new writer to verify into
     existence), sheds both write grants, idempotent, refuses only
     mid-handover; the way back is the SAME guarded handover with
     from_world=="released". Device-class and API-route proofs live in
     tests/test_release.py (pytest, not this script).
 13. nothing here ever touched audio hardware

Run from repo root: .venv/bin/python scripts/check_ownership.py
Isolated: temp files for every store; no LedFX I/O, no audio, no network.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def check(cond, label):
    if not cond:
        raise SystemExit(f"FAIL: {label}")
    print(f"ok: {label}")


td = Path(tempfile.mkdtemp(prefix="ownership-spec-"))

from fx import light_ownership as lo

lo.OWNERSHIP_FILE = td / "ownership.json"

#: A SECOND world, declared by this spec. SPECTRA is the only real one — the
#: world this record used to arbitrate against, `spot-effects`, is retired
#: with the separate LedFX program it drove — but the never-two-writers
#: ordering below IS the Admiral's architecture decision, and its state
#: machine stays generic over `lo.WORLDS`. Proving quiesce-before-activate,
#: a lying quiesce, grant world-binding and every failure landing needs a
#: from-world to land back on, so this spec names one. Nothing outside this
#: process ever sees it: `lo.OWNERSHIP_FILE` is a temp file (above) and
#: `lo.WORLDS` is read at call time, never snapshotted.
OTHER_WORLD = "other-world"
lo.WORLDS = (lo.SPECTRA, OTHER_WORLD)

# ── 1. the shipped default ───────────────────────────────────────────────────
check(lo.load().owner == lo.RELEASED,
      "missing record = the shipped default: RELEASED — nobody drives the "
      "room until something takes it")
check(not lo.writes_allowed(lo.SPECTRA) and not lo.writes_allowed(OTHER_WORLD),
      "default grants: NOBODY writes")
check(not lo.OWNERSHIP_FILE.exists(),
      "reading the default never creates the file")

# From here the spec starts from a world that IS driving — that is the
# subject of every handover proof below.
lo._save(lo.OwnershipRecord(owner=OTHER_WORLD))

# ── 2. one owner by construction: the full grant matrix ──────────────────────
# Every reachable record state grants AT MOST one world; handing-over grants
# neither (the orchestrator's step-gated activation grant is the only power
# that exists mid-switch).


def _writers():
    return [w for w in lo.WORLDS if lo.writes_allowed(w)]


check(_writers() == [OTHER_WORLD], "settled other world: one writer")

h = lo.begin_handover(lo.SPECTRA)
check(lo.load().owner == lo.HANDING_OVER
      and lo.load().handover.step == lo.STEP_QUIESCING,
      "begin_handover: owner=handing-over, step=quiescing")
check(_writers() == [], "handing-over (quiescing): ZERO writers")
lo.mark_quiesced(h.token)
check(_writers() == [], "handing-over (activating): ZERO writers")
lo.commit(h.token)
check(_writers() == [lo.SPECTRA], "settled spectra: one writer")

h_back = lo.begin_handover(OTHER_WORLD)
check(_writers() == [], "reverse handover in flight: ZERO writers")
lo.mark_quiesced(h_back.token)
lo.commit(h_back.token)
check(_writers() == [OTHER_WORLD],
      "reverse commit: the other world again — at most one writer in every "
      "state visited (the record has ONE owner field; two owners are "
      "unrepresentable)")

# ── 3. transition legality ───────────────────────────────────────────────────
try:
    lo.begin_handover(OTHER_WORLD)
    check(False, "begin to the current owner must refuse")
except lo.OwnershipError:
    check(True, "begin to the current owner refuses")

h = lo.begin_handover(lo.SPECTRA)
try:
    lo.begin_handover(lo.SPECTRA)
    check(False, "double begin must refuse")
except lo.OwnershipError:
    check(True, "double begin refuses (one handover at a time)")

try:
    lo.commit(h.token)
    check(False, "commit before the quiesce gate must refuse")
except lo.OwnershipError:
    check(True, "commit before the quiesce gate refuses — the two-step "
                "cannot be skipped")

try:
    lo.mark_quiesced("not-the-token")
    check(False, "foreign token must refuse")
except lo.OwnershipError:
    check(True, "foreign token refuses (only the orchestrator advances)")

lo.mark_quiesced(h.token)
try:
    lo.mark_quiesced(h.token)
    check(False, "double quiesce-mark must refuse")
except lo.OwnershipError:
    check(True, "double quiesce-mark refuses")

rec = lo.abort(h.token, "spec: forced failure")
check(rec.owner == OTHER_WORLD and rec.handover is None,
      "abort from activating lands at the from-world — single owner, "
      "never split")
try:
    lo.abort(h.token, "again")
    check(False, "abort after landing must refuse")
except lo.OwnershipError:
    check(True, "abort after landing refuses (no handover in flight)")

# ── 4. activation grants and the quiesce gate ────────────────────────────────
try:
    lo.mint_activation_grant(lo.SPECTRA)
    check(False, "grant without ownership must refuse")
except lo.OwnershipError:
    check(True, "no grant while another world owns")

h = lo.begin_handover(lo.SPECTRA)
try:
    lo.mint_activation_grant(lo.SPECTRA)
    check(False, "grant during quiescing must refuse")
except lo.OwnershipError:
    check(True, "no grant before the quiesce gate — the new writer cannot "
                "start while the old one may still be running")
lo.mark_quiesced(h.token)
g = lo.mint_activation_grant(lo.SPECTRA)
check(lo.grant_valid(g, lo.SPECTRA), "grant mints only past the quiesce gate")
check(not lo.grant_valid(g, OTHER_WORLD), "grant is world-bound")
lo.abort(h.token, "spec: abort invalidates grants")
check(not lo.grant_valid(g, lo.SPECTRA),
      "abort kills the grant — a stale grant dies with the state that "
      "minted it")

h = lo.begin_handover(lo.SPECTRA)
lo.mark_quiesced(h.token)
g = lo.mint_activation_grant(lo.SPECTRA)
lo.commit(h.token)
check(lo.grant_valid(g, lo.SPECTRA),
      "commit keeps the grant (spectra now owns outright)")
h_back = lo.begin_handover(OTHER_WORLD)
check(not lo.grant_valid(g, lo.SPECTRA),
      "the reverse handover's begin kills spectra's grant instantly")
lo.mark_quiesced(h_back.token)
lo.commit(h_back.token)

# ── 5. durability, history, corrupt-record fail-safe ─────────────────────────
on_disk = json.loads(lo.OWNERSHIP_FILE.read_text())
check(on_disk["owner"] == OTHER_WORLD,
      "the record is durable and inspectable on disk")
check(any(e["event"] == "handover_abort" for e in on_disk["history"]),
      "failure landings are written into the history trail")
for i in range(60):
    hx = lo.begin_handover(lo.SPECTRA)
    lo.abort(hx.token, f"spec churn {i}")
check(len(lo.load().history) <= lo.HISTORY_LIMIT, "history is bounded")

lo.OWNERSHIP_FILE.write_text("{ not json !!")
check(lo.load().owner == lo.RELEASED,
      "corrupt record fails safe to the shipped default (released), never "
      "raises into a write path")
lo.OWNERSHIP_FILE.unlink()
lo._save(lo.OwnershipRecord(owner=OTHER_WORLD))  # a driving world again

# ── 6. crash-orphaned handover recovery ──────────────────────────────────────
h = lo.begin_handover(lo.SPECTRA)
check(lo.recover_stale_handover() is False,
      "a young handing-over record is left alone (may be a live orchestrator)")
raw = json.loads(lo.OWNERSHIP_FILE.read_text())
raw["handover"]["started_at"] = time.time() - 3600
lo.OWNERSHIP_FILE.write_text(json.dumps(raw))
check(lo.recover_stale_handover() is True
      and lo.load().owner == OTHER_WORLD,
      "a stale orphan lands back at the from-world (safe single owner)")

# ── 7. (retired) the second world's write-plane gate ────────────────────────
# This section proved three things about `api/ledfx_client.py`, the OTHER
# world's HTTP write plane to the separate LedFX program: that `_request`
# shed every call while that world did not own the room, that its
# LedFX-restart watchdog went dormant when not owner (merge-scout §4d's
# resurrect trap), and that the systemd write-plane watchdog read a
# surrendered ownership as alive. All three went with the program itself
# (the Admiral, 2026-12-24: "we don't ever use the old spotfx world or old
# ledfx, only spectra"); the watchdog is now a plain process-liveness ping
# with no predicate to prove (tests/test_write_plane_watchdog.py).

# ── 8. SPECTRA's ONE write seam refuses unless the record grants it ──────────
from spectra.services import fx_seam

h = lo.begin_handover(lo.SPECTRA)
lo.mark_quiesced(h.token)
lo.commit(h.token)  # owner = spectra
try:
    asyncio.run(fx_seam.apply_writes([]))
    check(False, "the seam must refuse while the live stack is not up")
except fx_seam.HostNotReady:
    check(True, "seam under spectra ownership takes the in-process route, "
                "and refuses while no live host is installed rather than "
                "starting one of its own")

hb = lo.begin_handover(OTHER_WORLD)
try:
    asyncio.run(fx_seam.apply_writes([]))
    check(False, "seam must refuse during a handover")
except fx_seam.HandoverInProgress:
    check(True, "seam REFUSES mid-handover — nobody writes while the room "
                "changes hands")
lo.mark_quiesced(hb.token)
lo.commit(hb.token)  # owner = the other world
try:
    asyncio.run(fx_seam.apply_writes([]))
    check(False, "the seam must refuse while SPECTRA does not own")
except fx_seam.HandoverInProgress:
    check(True, "seam under another world's ownership REFUSES — SPECTRA "
                "writes only what the record grants it, and the only "
                "transport it has is the in-process facade")

# ── 9. the device layer refuses non-dummy devices without a live grant ───────
from fx.host import FxHost
from fx import headless
from fx.consts import CONFIGURATION_VERSION

live_dir = td / "fx-live"
live_dir.mkdir()
(live_dir / "config.json").write_text(json.dumps({
    "configuration_version": CONFIGURATION_VERSION,
    "devices": [{"id": "spec-ddp", "type": "ddp",
                 "config": {"name": "spec-ddp", "ip_address": "127.0.0.1",
                            "port": 4048, "pixel_count": 8}}],
    "virtuals": [],
}))


async def _try_start(grant):
    host = FxHost(str(live_dir), live_grant=grant)
    try:
        await host.start()
        return host, None
    except lo.OwnershipError as exc:
        return host, exc


host, err = asyncio.run(_try_start(None))
check(err is not None and len(list(host.devices.values())) == 0,
      "FxHost refuses a non-dummy device config without a grant — BEFORE "
      "creating any device")

h = lo.begin_handover(lo.SPECTRA)
lo.mark_quiesced(h.token)
g = lo.mint_activation_grant(lo.SPECTRA)
lo.abort(h.token, "spec: stale the grant")
host, err = asyncio.run(_try_start(g))
check(err is not None and len(list(host.devices.values())) == 0,
      "FxHost refuses a STALE grant (state changed since minting)")


async def _granted_start():
    h = lo.begin_handover(lo.SPECTRA)
    lo.mark_quiesced(h.token)
    grant = lo.mint_activation_grant(lo.SPECTRA)
    host = FxHost(str(live_dir), live_grant=grant)
    await host.start()
    created = len(list(host.devices.values()))
    await host.shutdown()
    lo.commit(h.token)
    return created


check(asyncio.run(_granted_start()) == 1,
      "the SAME config starts under a valid step-gated grant — the gate is "
      "ownership, not capability")
hb = lo.begin_handover(OTHER_WORLD)
lo.mark_quiesced(hb.token)
lo.commit(hb.token)


async def _dummy_start():
    dummy_dir = td / "fx-dummy"
    headless.write_headless_config(str(dummy_dir))
    host = FxHost(str(dummy_dir))
    await host.start()
    n = len(list(host.devices.values()))
    await host.shutdown()
    return n


check(asyncio.run(_dummy_start()) == 1,
      "dummy-only configs (the headless harness) need no grant and never "
      "read the record")

# ── 10. the orchestrator's failure landings ──────────────────────────────────
from spectra.services.handover import HandoverFailed, run_handover


class ScriptedSide:
    def __init__(self, name, *, quiesce_ok=True, verify_quiesced_result=True,
                 activate_ok=True, verify_active_result=True):
        self.name = name
        self.calls = []
        self._quiesce_ok = quiesce_ok
        self._verify_quiesced = verify_quiesced_result
        self._activate_ok = activate_ok
        self._verify_active = verify_active_result

    async def readiness_problems(self):
        return []

    async def quiesce(self):
        self.calls.append("quiesce")
        if not self._quiesce_ok:
            raise RuntimeError("scripted quiesce failure")

    async def verify_quiesced(self):
        self.calls.append("verify_quiesced")
        return self._verify_quiesced

    async def activate(self):
        self.calls.append("activate")
        if not self._activate_ok:
            raise RuntimeError("scripted activation failure")

    async def verify_active(self):
        self.calls.append("verify_active")
        return self._verify_active

    async def deactivate(self):
        self.calls.append("deactivate")


def _sides(**spectra_kw):
    return {
        OTHER_WORLD: ScriptedSide(OTHER_WORLD),
        lo.SPECTRA: ScriptedSide(lo.SPECTRA, **spectra_kw),
    }


# Success path: quiesce → verify → activate → verify → RE-verify (report
# gate e4i: the from-world must still be quiesced immediately before
# commit) → commit.
sides = _sides()
record = asyncio.run(run_handover(lo.SPECTRA, sides, grace_s=0))
check(record.owner == lo.SPECTRA
      and sides[OTHER_WORLD].calls
      == ["quiesce", "verify_quiesced", "verify_quiesced"]
      and sides[lo.SPECTRA].calls == ["activate", "verify_active"],
      "orchestrator: quiesce is VERIFIED before the new writer activates, "
      "and RE-verified immediately before commit")
hb = lo.begin_handover(OTHER_WORLD)
lo.mark_quiesced(hb.token)
lo.commit(hb.token)

# The lying quiesce: the stop call 'succeeds' but verification says the old
# writer is still running → the new writer must never start.
sides = _sides()
sides[OTHER_WORLD]._verify_quiesced = False
try:
    asyncio.run(run_handover(lo.SPECTRA, sides, grace_s=0))
    check(False, "lying quiesce must fail the handover")
except HandoverFailed:
    pass
check(lo.load().owner == OTHER_WORLD
      and "activate" not in sides[lo.SPECTRA].calls,
      "lying quiesce: the to-side NEVER activates (Hue/DDP single-writer "
      "protected) and the record lands at the from-world")
check("activate" in sides[OTHER_WORLD].calls,
      "…and the from-side is restored")

# Activation failure after a clean quiesce (e.g. the multi-second Hue DTLS
# handshake never completes): partial to-side is released FIRST, then the
# from-side restored, record lands single-owner.
sides = _sides(activate_ok=False)
try:
    asyncio.run(run_handover(lo.SPECTRA, sides, grace_s=0))
    check(False, "activation failure must fail the handover")
except HandoverFailed:
    pass
check(lo.load().owner == OTHER_WORLD and lo.load().handover is None,
      "activation failure lands at the from-world, handover cleared")
s_calls = sides[lo.SPECTRA].calls
check(s_calls.index("deactivate") < len(s_calls)
      and sides[OTHER_WORLD].calls[-1] == "activate",
      "rollback order: release the partial new writer BEFORE restoring the "
      "old one — never two writers even mid-rollback")

# ── 11. the readiness gate (order-8: refuse BEFORE quiesce) ──────────────────
from spectra.services.handover import (
    FX_LIVE_SEED_COMMAND,
    HandoverRefused,
    SpectraSide,
)

unseeded = SpectraSide(config_dir=str(td / "never-seeded"), open_audio=False)
sides = {OTHER_WORLD: ScriptedSide(OTHER_WORLD),
         lo.SPECTRA: unseeded}
try:
    asyncio.run(run_handover(lo.SPECTRA, sides, grace_s=0))
    check(False, "unseeded fx-live config must refuse the handover")
except HandoverRefused as exc:
    check(FX_LIVE_SEED_COMMAND in str(exc),
          "the refusal names the missing preparation and the seeder command")
check(sides[OTHER_WORLD].calls == [],
      "readiness gate: the OLD OWNER WAS NEVER QUIESCED — refusal happens "
      "before the record moves, room untouched")
check(lo.load().owner == OTHER_WORLD,
      "…and the record still says the other world owns")

empty_dir = td / "fx-live-empty"
empty_dir.mkdir()
(empty_dir / "config.json").write_text(
    json.dumps({"devices": [], "virtuals": []}))
sides = {OTHER_WORLD: ScriptedSide(OTHER_WORLD),
         lo.SPECTRA: SpectraSide(config_dir=str(empty_dir), open_audio=False)}
try:
    asyncio.run(run_handover(lo.SPECTRA, sides, grace_s=0))
    check(False, "empty fx-live config must refuse the handover")
except HandoverRefused:
    check(sides[OTHER_WORLD].calls == [],
          "empty config: handover refuses, old owner never quiesced")

# ── 12. the panic release: a third settled state, one atomic step ────────────
check(lo.load().owner == OTHER_WORLD, "settled at the other world before release")
rec = lo.release("spec: panic press")
check(rec.owner == lo.RELEASED, "release() lands owner=released")
check(not lo.writes_allowed(OTHER_WORLD) and not lo.writes_allowed(lo.SPECTRA),
      "released grants NO world — same shape as handing-over, but no "
      "new writer is coming up")
try:
    lo.mint_activation_grant(lo.SPECTRA)
    check(False, "no activation grant while released")
except lo.OwnershipError:
    check(True, "released refuses SPECTRA's device-layer grant too — "
                "FxHost.start() stays refused for any non-dummy config")

rec2 = lo.release("spec: second press")
check(rec2.owner == lo.RELEASED
      and any(e["event"] == "release_repeat" for e in rec2.history),
      "a second press is idempotent, not an error — a panic handle must "
      "never error on a repeat press")

h = lo.begin_handover(lo.SPECTRA)
try:
    lo.release("spec: cannot release mid-handover")
    check(False, "release mid-handover must refuse")
except lo.OwnershipError:
    check(True, "release refuses mid-handover (every transition here "
                "requires a settled owner first)")
lo.abort(h.token, "spec: land back at the other world")

# The way back reuses check_can_begin/begin_handover with ZERO special
# casing for from_world=="released" — it is an ordinary from-world; the
# quiesce-skip lives in the orchestrator (spectra/services/handover.py),
# proven with the real SpectraSide in tests/test_release.py.
lo.release("spec: released before the way-back begin")
h_back = lo.begin_handover(lo.SPECTRA)
check(h_back.from_world == lo.RELEASED,
      "begin_handover captures released as an ordinary from-world — no "
      "code change needed in the record for the way back")
lo.abort(h_back.token, "spec: land back at released")
check(lo.load().owner == lo.RELEASED,
      "abort() lands back at from_world generically — released included")

# ── 12b. the way back from released TOLERATES a partial activation (owner
#         ruling 2026-08-21: one unreachable device must not keep his whole
#         room dark) — and ONLY the way back from released ──────────────────
from spectra.services.handover import ActivationOutcome


class PartialSide(ScriptedSide):
    """verify_active() False with a structured outcome — the real
    SpectraSide's activation_outcome() shape: stack up, two of three
    expected virtuals driving, one device unconfirmed."""

    OUTCOME = ActivationOutcome(
        ok=False, stack_up=True,
        expected_ids=frozenset({"crystal-mapper", "tv-mapper", "single"}),
        device_gaps={"dining-table": "could not confirm live state: "
                                     "ValueError('WLED None: Failed to connect')"},
        detail="1 device(s) unconfirmed (dining-table: could not confirm "
               "live state: ValueError('WLED None: Failed to connect'))")

    async def verify_active(self):
        self.calls.append("verify_active")
        return False

    def verification_detail(self):
        return self.OUTCOME.detail

    def activation_outcome(self):
        return self.OUTCOME


check(lo.load().owner == lo.RELEASED, "settled at released before the way back")
sides = {OTHER_WORLD: ScriptedSide(OTHER_WORLD),
         lo.SPECTRA: PartialSide(lo.SPECTRA)}
record = asyncio.run(run_handover(lo.SPECTRA, sides, grace_s=0))
check(record.owner == lo.SPECTRA and record.handover is None,
      "from released, a PARTIAL activation COMMITS — the room comes up on "
      "every light that answered instead of aborting back to darkness")
check(sides[lo.SPECTRA].calls == ["activate", "verify_active"],
      "…the to-side is never deactivated (nothing that came up is torn down)")
check("PARTIAL" in record.history[-1]["detail"]
      and "dining-table" in record.history[-1]["detail"],
      "…and the record's own durable history note NAMES the skipped device")

# The SAME partial outcome on a handover FROM A RUNNING WORLD keeps the
# strict all-or-nothing rollback — a working show is genuinely at risk
# there and there is a real from-world to land on.
hb = lo.begin_handover(OTHER_WORLD)
lo.mark_quiesced(hb.token)
lo.commit(hb.token)
check(lo.load().owner == OTHER_WORLD, "settled at the other world (a running world)")
sides = {OTHER_WORLD: ScriptedSide(OTHER_WORLD),
         lo.SPECTRA: PartialSide(lo.SPECTRA)}
try:
    asyncio.run(run_handover(lo.SPECTRA, sides, grace_s=0))
    check(False, "a partial activation FROM a running world must still fail")
except HandoverFailed:
    pass
check(lo.load().owner == OTHER_WORLD
      and sides[lo.SPECTRA].calls == ["activate", "verify_active", "deactivate"]
      and sides[OTHER_WORLD].calls[-1] == "activate",
      "from a running world the SAME outcome rolls back strictly — partial "
      "new writer released, old writer restored; scope stays bounded")

# A HARD failure from released (not one expected virtual driving) still
# aborts back to released — a wholly dark stack is the order-8 class.
lo.release("spec: released again")


class HardSide(PartialSide):
    OUTCOME = ActivationOutcome(
        ok=False, stack_up=True,
        expected_ids=frozenset({"a", "b"}),
        virtual_gaps={"a": "not flushing frames", "b": "missing from the live host"},
        detail="nothing driving")


sides = {OTHER_WORLD: ScriptedSide(OTHER_WORLD),
         lo.SPECTRA: HardSide(lo.SPECTRA)}
try:
    asyncio.run(run_handover(lo.SPECTRA, sides, grace_s=0))
    check(False, "a hard failure from released must still abort")
except HandoverFailed:
    pass
check(lo.load().owner == lo.RELEASED
      and sides[lo.SPECTRA].calls[-1] == "deactivate",
      "from released, a HARD failure (not one expected virtual driving) "
      "still aborts back to released — never owner=spectra over a dark stack")

# ── 13. nothing here ever touched audio hardware ─────────────────────────────
from fx.audio_ingest import AudioIngestHub, LiveDeviceSource

try:
    LiveDeviceSource(AudioIngestHub()).open()
    check(False, "LiveDeviceSource.open() without allow_device must refuse")
except RuntimeError:
    check(True, "LiveDeviceSource.open() refuses without allow_device=True")

from fx.compat_sounddevice import _LazySounddevice

check(_LazySounddevice._module is None,
      "the whole spec ran without loading sounddevice — no audio hardware "
      "was touched")

print("\nALL OWNERSHIP INVARIANTS HOLD")
