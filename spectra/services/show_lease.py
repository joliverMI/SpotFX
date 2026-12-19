"""THE LIGHT SHOW's CRASH LEASE (HOUS-261 — House's Lights Out party game,
Captain DJ's answer, 2026-12-19: /home/infinitary/house-dj/from-dj/
HOUS-261-1.md is the contract this module codes against).

Lights Out drives the room through the Light Show's ordinary `/fire` and
`/end` calls on the SAME Light Show every other caller shares. The gap this
module closes: if Lights Out crashes mid-game, nothing presses End show, so
its look stays up forever. A lease is a time-boxed claim an external owner
renews while it is alive; let the renews stop and the SAME `show_actions.
end_show()` a press of End show runs, runs on its own.

ONE LEASE AT A TIME. The lease itself is stored on `LightShowState.lease`
(show_store.py), right beside the holds and baselines it guards, so it
persists exactly as they do across a restart. Only the owner holding it may
renew or re-acquire it; a different owner is refused with 409 and told who
holds it. This module never decides who *should* hold it — it only holds
the one claim it is given and times it out.

THE LAPSE WATCHER (`run_supervised`, started in spectra/app.py beside the
Light Show's own output supervisor) ticks about once a second. Past
`expires_at` with no renew, it clears the lease FIRST (so a slow end_show()
can never be raced into running twice for the same lapse) and then runs the
same `show_actions.end_show()` a press of End show runs, with the default
fade. `live_check()` and `standby_active()` below also read `expires_at`
directly, so a fire or a standby render-time check never has to wait for
this tick to catch up.

STANDBY is NOT a setting written anywhere. `standby_active()` is read by
`spectra/services/house.py`'s `gate()` and `spectra/services/
ambient_music_gate.py`'s `reconcile()` to hold the house-lighting layer and
ambient off IN WHAT SPECTRA RENDERS while the lease lives — their own
stored switches and his chosen mode are never touched. The lease ending by
any path (lapse, End show, DELETE) simply stops being true, so a crash under
standby leaves nothing saved that needs putting back.

ENDING. Three paths clear the lease and each names why on `GET /lease`'s
`last_ended`:
  * the lapse watcher — "lease lapsed (<owner>)"
  * `POST /light-show/end` (his End show, from anywhere) — "End show"
  * `DELETE /light-show/lease/{id}` with `?end_show=false` — "released"
`DELETE .../lease/{id}` WITHOUT that flag clears the lease with reason
"End show" and then runs `show_actions.end_show()` itself — the same path
as his own End show, because that is what it is.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Optional

from spectra.models.light_show import Lease, now_ms
from spectra.services import show_store

logger = logging.getLogger(__name__)

MIN_LEASE_S = 5.0
MAX_LEASE_S = 120.0
LAPSE_TICK_S = 1.0


class LeaseConflict(Exception):
    """A different owner already holds the one lease."""

    def __init__(self, held_by: str):
        super().__init__(f"{held_by!r} already holds the lease")
        self.held_by = held_by


class LeaseGone(Exception):
    """The named lease is not the live one — it lapsed, was ended, or
    never existed. `str(exc)` names which."""


def _lease_dict(lease: Lease) -> dict:
    return {"lease_id": lease.lease_id, "owner": lease.owner,
            "lease_s": lease.lease_s, "standby": lease.standby,
            "expires_at": lease.expires_at,
            "expires_in_ms": max(0, lease.expires_at - now_ms())}


def start(owner: str, lease_s: float, standby: bool = False) -> Lease:
    """Start a lease, or — the same owner holding the live one — renew it
    in place (repeating the call does no harm). A different owner already
    holding it is refused outright; this module never arbitrates who
    *should* win, only who already has it."""
    owner = (owner or "").strip()
    if not owner:
        raise ValueError("a lease needs an owner")
    if not (MIN_LEASE_S <= lease_s <= MAX_LEASE_S):
        raise ValueError(f"lease_s must be between {MIN_LEASE_S:g} and "
                         f"{MAX_LEASE_S:g}")
    st = show_store.state()
    current = st.lease
    if current is not None and current.owner != owner:
        raise LeaseConflict(current.owner)
    if current is not None and current.lease_id:
        lease = current.model_copy(update={
            "lease_s": lease_s, "standby": bool(standby),
            "expires_at": now_ms() + int(lease_s * 1000)})
    else:
        lease = Lease(owner=owner, lease_s=lease_s, standby=bool(standby),
                      expires_at=now_ms() + int(lease_s * 1000))
    st.lease = lease
    show_store.save_state()
    return lease


def renew(lease_id: str) -> int:
    """Push the live lease's `expires_at` out by its own `lease_s`.
    Returns the new `expires_at`. Raises `LeaseGone` naming why when
    `lease_id` is not the live, unexpired lease — the same `live_check()`
    a `/fire` call goes through, so a renew landing in the ~1s window
    after expiry but before the lapse watcher's next tick is refused like
    a fire would be, rather than resurrecting a lease already dead."""
    reason = live_check(lease_id)
    if reason is not None:
        raise LeaseGone(reason)
    lease = show_store.state().lease
    lease.expires_at = now_ms() + int(lease.lease_s * 1000)
    show_store.save_state()
    return lease.expires_at


def _gone_reason(lease_id: str) -> str:
    st = show_store.state()
    last = st.last_lease_ended
    if last is not None and last.get("lease_id") == lease_id:
        return last.get("reason") or "ended"
    return "no such lease"


def get() -> Optional[Lease]:
    return show_store.state().lease


def status() -> dict:
    st = show_store.state()
    return {"lease": _lease_dict(st.lease) if st.lease is not None else None,
            "last_ended": st.last_lease_ended}


def live_check(lease_id: str) -> Optional[str]:
    """None while `lease_id` is the live, unexpired lease; otherwise the
    reason a `/fire` or `/renew` against it must refuse (410)."""
    st = show_store.state()
    lease = st.lease
    if lease is not None and lease.lease_id == lease_id:
        if now_ms() < lease.expires_at:
            return None
        return f"lease lapsed ({lease.owner})"
    return _gone_reason(lease_id)


def standby_active() -> bool:
    """Is a live, unexpired lease asking the house-lighting layer and
    ambient to hold off in what Spectra renders right now? Read directly
    off `expires_at` rather than waiting for the lapse watcher's own tick,
    so a render-time check never lags it."""
    st = show_store.state()
    lease = st.lease
    return bool(lease is not None and lease.standby and now_ms() < lease.expires_at)


def clear(reason: str) -> Optional[Lease]:
    """Drop the live lease (if any), recording why. Safe to call with no
    lease live — every ending path (End show, a lapse, a DELETE) calls
    this unconditionally rather than checking first."""
    st = show_store.state()
    lease = st.lease
    if lease is None:
        return None
    st.lease = None
    st.last_lease_ended = {"reason": reason, "at": now_ms(),
                           "lease_id": lease.lease_id, "owner": lease.owner}
    show_store.save_state()
    return lease


def apply_boot_window() -> None:
    """Called once, at process start, before the lapse watcher's first
    tick: a lease that survived a restart gets ONE fresh window to be
    renewed in — `max(the stored deadline, boot + its own lease_s)` — so a
    restart during a live game does not strand Lights Out on a deadline
    that may already be in the past. Holds already persist across a
    restart on their own; this only decides how long the lease that
    guards them gets before End show runs."""
    st = show_store.state()
    lease = st.lease
    if lease is None:
        return
    fresh = now_ms() + int(lease.lease_s * 1000)
    if fresh > lease.expires_at:
        lease.expires_at = fresh
        show_store.save_state()


async def _lapse_check() -> None:
    st = show_store.state()
    lease = st.lease
    if lease is None or now_ms() < lease.expires_at:
        return
    owner = lease.owner
    # Cleared BEFORE end_show() runs: a slow or re-entrant tick then sees
    # no lease and does nothing more, so end_show() never runs twice for
    # the same lapse.
    clear(f"lease lapsed ({owner})")
    from spectra.services import show_actions
    try:
        await show_actions.end_show()
    except Exception:                                    # noqa: BLE001
        logger.exception("light show lease: lapse end_show failed (%s)", owner)
        return
    try:
        from spectra.services import fire_history
        fire_history.record_fire("show", f"lease lapsed ({owner})",
                                 {"owner": owner})
    except Exception:                                    # noqa: BLE001
        pass


async def run_supervised() -> None:
    apply_boot_window()
    while True:
        try:
            await _lapse_check()
        except Exception:                                # noqa: BLE001
            logger.exception("light show lease: lapse watcher tick failed")
        await asyncio.sleep(LAPSE_TICK_S)


def reset() -> None:
    """Tests."""
    st = show_store.state()
    st.lease = None
    st.last_lease_ended = None
