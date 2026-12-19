"""THE LIGHT SHOW's CRASH LEASE (HOUS-261 — House's Lights Out party game,
Captain DJ's answer, 2026-12-19: /home/infinitary/house-dj/from-dj/
HOUS-261-1.md). spectra/services/show_lease.py is the binding statement.

No live access, ever: nothing here touches a real LedFX instance, Hue
bridge, or the live spectra.service — the gate, the live host and Hue are
faked at their seams, same as tests/test_light_show.py and
tests/test_ambient_music_gate.py.
"""
from __future__ import annotations

import asyncio

import pytest

from spectra.models.light_show import now_ms
from spectra.services import house, show_actions, show_lease, show_output, show_store


def _run(coro):
    return asyncio.run(coro)


@pytest.fixture
def gate_open(monkeypatch):
    """The Light Show's own gate (show_output.refusal, and the two halves
    house.gate() reads directly) forced open, so /fire, /end and the
    house layer all see SPECTRA owning a live room instead of refusing —
    the same shape as tests/test_light_show.py's `room` fixture, trimmed
    to what the lease endpoints need (no device output is touched by an
    empty show state)."""
    monkeypatch.setattr(show_output, "refusal", lambda: None)
    monkeypatch.setattr(show_output, "ownership_refusal", lambda: None)
    monkeypatch.setattr(show_output, "standdown_reason", lambda: None)
    return None


# ── start / renew / 409 / 410 ──────────────────────────────────────────────

def test_start_returns_a_live_lease():
    lease = show_lease.start("lights-out", 15)
    assert lease.owner == "lights-out" and lease.lease_s == 15
    assert lease.standby is False
    assert lease.expires_at > now_ms()
    assert show_lease.get() is lease


def test_same_owner_reacquiring_renews_in_place_idempotent():
    first = show_lease.start("lights-out", 15)
    second = show_lease.start("lights-out", 20, standby=True)
    assert second.lease_id == first.lease_id
    assert second.lease_s == 20 and second.standby is True


def test_a_different_owner_gets_409_naming_the_holder():
    show_lease.start("lights-out", 15)
    with pytest.raises(show_lease.LeaseConflict) as exc:
        show_lease.start("someone-else", 15)
    assert exc.value.held_by == "lights-out"


def test_lease_s_out_of_bounds_is_refused():
    with pytest.raises(ValueError):
        show_lease.start("lights-out", 4.9)
    with pytest.raises(ValueError):
        show_lease.start("lights-out", 120.1)


def test_renew_pushes_expires_at_out(monkeypatch):
    t = {"now": 1_000_000}
    monkeypatch.setattr(show_lease, "now_ms", lambda: t["now"])
    lease = show_lease.start("lights-out", 15)
    assert lease.expires_at == 1_000_000 + 15_000
    t["now"] += 10_000
    new_expiry = show_lease.renew(lease.lease_id)
    assert new_expiry == t["now"] + 15_000


def test_renew_a_gone_lease_returns_410_naming_why():
    lease = show_lease.start("lights-out", 15)
    show_lease.clear("End show")
    with pytest.raises(show_lease.LeaseGone, match="End show"):
        show_lease.renew(lease.lease_id)


def test_renew_an_unknown_lease_id_says_no_such_lease():
    with pytest.raises(show_lease.LeaseGone, match="no such lease"):
        show_lease.renew("never-existed")


def test_renew_an_expired_but_not_yet_lapsed_lease_refuses(monkeypatch):
    """The lapse watcher ticks about once a second; a renew landing in
    that window must see the same dead lease a `/fire` would
    (`live_check`), not resurrect it by skipping the expiry check."""
    t = {"now": 1_000_000}
    monkeypatch.setattr(show_lease, "now_ms", lambda: t["now"])
    lease = show_lease.start("lights-out", 15)
    t["now"] += 20_000
    with pytest.raises(show_lease.LeaseGone, match="lapsed"):
        show_lease.renew(lease.lease_id)
    # the failed renew must not itself clear it — only the watcher's own
    # tick does, same as a refused /fire leaves it for the watcher to reap
    assert show_lease.get() is not None


# ── /fire with lease_id ─────────────────────────────────────────────────────

def test_fire_with_a_dead_lease_refuses_and_runs_nothing(gate_open):
    from fastapi.testclient import TestClient
    from spectra.app import create_app
    client = TestClient(create_app())
    r = client.post("/api/light-show/fire", json={
        "actions": [{"kind": "display_mode", "params": {"mode": "dark"}}],
        "lease_id": "never-existed"})
    assert r.status_code == 410
    assert "reason" in r.json()
    from spectra.services import room_controls
    assert room_controls.load_room_controls().display_mode == "default"


def test_fire_with_an_expired_but_not_yet_lapsed_lease_refuses(gate_open, monkeypatch):
    """The watcher checks about once a second; a fire that lands in that
    small window must still see a dead lease rather than a stale live
    one — `live_check` reads `expires_at` directly rather than waiting."""
    t = {"now": 1_000_000}
    monkeypatch.setattr(show_lease, "now_ms", lambda: t["now"])
    lease = show_lease.start("lights-out", 15)
    t["now"] += 20_000
    from fastapi.testclient import TestClient
    from spectra.app import create_app
    client = TestClient(create_app())
    r = client.post("/api/light-show/fire", json={
        "actions": [{"kind": "display_mode", "params": {"mode": "dark"}}],
        "lease_id": lease.lease_id})
    assert r.status_code == 410
    assert "lapsed" in r.json()["reason"]


def test_fire_with_a_live_lease_runs_normally(gate_open):
    from fastapi.testclient import TestClient
    from spectra.app import create_app
    client = TestClient(create_app())
    lease = show_lease.start("lights-out", 15)
    r = client.post("/api/light-show/fire", json={
        "actions": [{"kind": "display_mode", "params": {"mode": "dark"}}],
        "lease_id": lease.lease_id})
    assert r.status_code == 200
    from spectra.services import room_controls
    assert room_controls.load_room_controls().display_mode == "dark"


def test_fire_without_a_lease_id_is_byte_for_byte_unchanged(gate_open):
    """Every caller that never mentions a lease is untouched by this
    feature — the one asked-for invariant from the contract's last line."""
    from fastapi.testclient import TestClient
    from spectra.app import create_app
    client = TestClient(create_app())
    show_lease.start("lights-out", 15)          # a lease is live for SOMEONE
    r = client.post("/api/light-show/fire", json={
        "actions": [{"kind": "display_mode", "params": {"mode": "light"}}]})
    assert r.status_code == 200
    from spectra.services import room_controls
    assert room_controls.load_room_controls().display_mode == "light"


# ── lapse: End show runs exactly once ───────────────────────────────────────

def test_lapse_runs_end_show_exactly_once(monkeypatch):
    t = {"now": 1_000_000}
    monkeypatch.setattr(show_lease, "now_ms", lambda: t["now"])
    calls = []
    real_end_show = show_actions.end_show

    async def counted_end_show(*a, **kw):
        calls.append(1)
        return await real_end_show(*a, **kw)
    monkeypatch.setattr(show_actions, "end_show", counted_end_show)
    lease = show_lease.start("lights-out", 15)
    t["now"] += 20_000
    _run(show_lease._lapse_check())
    _run(show_lease._lapse_check())             # a second tick: no-op
    assert len(calls) == 1
    assert show_lease.get() is None
    status = show_lease.status()
    assert status["last_ended"]["reason"] == "lease lapsed (lights-out)"
    assert status["last_ended"]["lease_id"] == lease.lease_id


def test_a_live_lease_does_not_lapse_early(monkeypatch):
    t = {"now": 1_000_000}
    monkeypatch.setattr(show_lease, "now_ms", lambda: t["now"])
    show_lease.start("lights-out", 15)
    t["now"] += 5_000
    _run(show_lease._lapse_check())
    assert show_lease.get() is not None


# ── POST /end ends the lease ────────────────────────────────────────────────

def test_post_end_ends_the_lease_reason_end_show(gate_open):
    from fastapi.testclient import TestClient
    from spectra.app import create_app
    client = TestClient(create_app())
    lease = show_lease.start("lights-out", 15)
    r = client.post("/api/light-show/end")
    assert r.status_code == 200
    assert show_lease.get() is None
    g = client.get("/api/light-show/lease")
    assert g.json()["lease"] is None
    assert g.json()["last_ended"]["reason"] == "End show"
    assert g.json()["last_ended"]["lease_id"] == lease.lease_id


def test_post_end_with_no_lease_is_a_harmless_no_op(gate_open):
    from fastapi.testclient import TestClient
    from spectra.app import create_app
    client = TestClient(create_app())
    r = client.post("/api/light-show/end")
    assert r.status_code == 200
    assert show_lease.get() is None


# ── DELETE /lease/{id}, with and without end_show ───────────────────────────

def test_delete_lease_default_ends_lease_and_runs_end_show(gate_open):
    from fastapi.testclient import TestClient
    from spectra.app import create_app
    client = TestClient(create_app())
    lease = show_lease.start("lights-out", 15)
    r = client.delete(f"/api/light-show/lease/{lease.lease_id}")
    assert r.status_code == 200
    body = r.json()
    assert body["lease"] == "ended"
    assert "released_devices" in body            # End show's own report
    assert show_lease.get() is None
    assert show_lease.status()["last_ended"]["reason"] == "End show"


def test_delete_lease_end_show_false_only_releases(gate_open):
    from fastapi.testclient import TestClient
    from spectra.app import create_app
    client = TestClient(create_app())
    show_output.set_state(["sl"], "dark", source="action")
    lease = show_lease.start("lights-out", 15)
    r = client.delete(f"/api/light-show/lease/{lease.lease_id}?end_show=false")
    assert r.status_code == 200
    assert r.json() == {"lease": "released"}
    assert show_lease.get() is None
    assert show_lease.status()["last_ended"]["reason"] == "released"
    # the look is untouched — End show never ran
    assert "sl" in show_store.state().holds


def test_delete_an_unknown_lease_id_is_404(gate_open):
    from fastapi.testclient import TestClient
    from spectra.app import create_app
    client = TestClient(create_app())
    r = client.delete("/api/light-show/lease/never-existed")
    assert r.status_code == 404


# ── restart: one fresh window, then lapses if unclaimed ─────────────────────

def test_restart_gives_a_persisted_lease_one_fresh_window(monkeypatch):
    t = {"now": 1_000_000}
    monkeypatch.setattr(show_lease, "now_ms", lambda: t["now"])
    lease = show_lease.start("lights-out", 15)
    # time passes well beyond the original deadline before the "restart"
    t["now"] += 10 * 60_000
    assert lease.expires_at < t["now"]
    show_lease.apply_boot_window()
    refreshed = show_lease.get()
    assert refreshed is not None
    assert refreshed.expires_at == t["now"] + 15_000     # boot + lease_s
    # unclaimed through that fresh window: it lapses, same as any other
    t["now"] += 20_000
    _run(show_lease._lapse_check())
    assert show_lease.get() is None


def test_restart_with_no_lease_is_a_no_op():
    show_lease.apply_boot_window()
    assert show_lease.get() is None


# ── standby: render-time only, saved switches untouched ────────────────────

def test_standby_holds_house_off_without_writing_house_enabled():
    assert house.house_enabled() is True              # the house suite default
    show_lease.start("lights-out", 15, standby=True)
    kind, reason = house.gate()
    assert kind == "off" and "lease" in reason
    # the cutover switch on disk never moved
    assert house.house_enabled() is True


def test_standby_off_leaves_house_gate_on_its_own_switch(gate_open):
    show_lease.start("lights-out", 15, standby=False)
    kind, reason = house.gate()
    assert kind is None                                # no mode is set either way
    assert house.house_enabled() is True


def test_standby_forces_ambient_desired_off_without_writing_the_toggle(monkeypatch):
    from spectra.services import ambient_music_gate, room_controls
    room_controls.save_room_controls(room_controls.RoomControlState(ambient_enabled=True))
    applied = {}

    async def fake_apply(controls, desired, color, group_ids, **kw):
        applied["desired"] = desired
        return {"status": "no-op"}
    monkeypatch.setattr(ambient_music_gate, "_apply", fake_apply)
    show_lease.start("lights-out", 15, standby=True)

    _run(ambient_music_gate.reconcile(False))

    assert applied["desired"] is False
    # the saved toggle is exactly what we wrote — the lease never touched it
    assert room_controls.load_room_controls().ambient_enabled is True


def test_standby_ending_un_holds_ambient_again(monkeypatch):
    from spectra.services import ambient_music_gate, room_controls
    room_controls.save_room_controls(room_controls.RoomControlState(ambient_enabled=True))
    applied = {}

    async def fake_apply(controls, desired, color, group_ids, **kw):
        applied["desired"] = desired
        return {"status": "no-op"}
    monkeypatch.setattr(ambient_music_gate, "_apply", fake_apply)
    lease = show_lease.start("lights-out", 15, standby=True)
    show_lease.clear("End show")

    _run(ambient_music_gate.reconcile(False))

    assert applied["desired"] is True
