"""Device-preview strip — offline proof (data/spectra-device-preview-plan/
report.md + the pause requirement appended to it, 2026-08-15).

Sections:
  1. Store round-trip + the default-favourites population (room_topology's
     genuinely-driven ground truth, capped, sorted).
  2. Relay protocol, socket-free: _active_event wanting (or not wanting) an
     upstream subscription under every paused/favourites combination.
  3. API surface (favorites GET/PUT, status, pause/resume) via TestClient.
  5. THE 2026-08-16 CORRECTION — the in-process facade source (the only
     source there is): ownership-routed source selection (_source_mode),
     real frames off a genuine fx.headless render thread with no websocket
     at all, and the genuine-stop pause/auto-pause proofs.
  6. Preview frame delivery — the single-slot mailbox and its sender.

Sections 4 (a fake-LedFX WebSocket server proving pause really closed the
relay's upstream socket) and two frame-handling tests in section 2 went with
the source they proved: the separate LedFX program is retired (the Admiral,
2026-12-24: "we don't ever use the old spotfx world or old ledfx, only
spectra"), and section 5 already re-proves genuine-stop against the
in-process source that replaced it.

No network I/O; no audio (fx.headless.silence_audio, via
start_headless_host), no real spectra.service ports, and section 5's
ownership record lives under an isolated tmp path, never this worktree's own
storage/spectra/ownership.json.
"""
from __future__ import annotations

import asyncio
import base64
import json
import socket

import numpy as np
import pytest
from fastapi import FastAPI, WebSocket, WebSocketDisconnect


def _run(coro):
    return asyncio.run(coro)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(autouse=True)
def _isolated_storage(tmp_path, monkeypatch):
    from spectra import config as scfg
    monkeypatch.setattr(scfg, "SPECTRA_STORAGE", tmp_path)
    monkeypatch.setattr(scfg, "DEVICE_PREVIEW_FILE", tmp_path / "device_preview.json")
    monkeypatch.setattr(scfg, "SCENES_FILE", tmp_path / "scenes.json")

    from fx import device_model
    monkeypatch.setattr(device_model, "CATEGORIES_FILE", tmp_path / "device_categories.json")
    device_model.refresh()


@pytest.fixture(autouse=True)
def _reset_singleton_relay():
    """dp.relay (unlike everything else in this module) is a bare
    module-level singleton, same no-DI-seam shape conftest.py already
    flags for fire_history/ambient_music_gate — the one test that reaches
    it through the live API (test_api_favorites_status_pause_resume) would
    otherwise leak favourites/paused state into whichever test runs next."""
    from spectra.services import device_preview as dp

    def _reset():
        dp.relay.set_favorites([])
        dp.relay.paused = False
        dp.relay._sync()
        dp.relay.connected = False
        dp.relay.frames_received = 0
        dp.relay.frames_relayed = 0
    _reset()
    yield
    _reset()


def _write_categories(tmp_path, virtuals):
    from fx import device_model
    (tmp_path / "device_categories.json").write_text(json.dumps({
        "strips": {"name": "strips", "virtuals": list(virtuals), "effects": []},
    }))
    device_model.refresh()


# ── 1. store + default population ────────────────────────────────────────

def test_store_round_trips(tmp_path):
    from spectra.services import device_preview as dp

    assert dp.load_state() == dp.DevicePreviewState()
    state = dp.DevicePreviewState(favorite_virtual_ids=["a", "b"], paused=True)
    dp.save_state(state)
    assert dp.load_state() == state
    assert not list(tmp_path.glob("**/*.tmp")), "atomic write leaves no temp file behind"


def test_default_favorites_from_genuinely_driven_ground_truth_sorted_and_capped(tmp_path):
    from spectra.services import device_preview as dp

    _write_categories(tmp_path, ["zebra", "alpha", "mid", "delta", "echo", "foxtrot"])
    assert dp.default_favorite_ids() == ["alpha", "delta", "echo", "foxtrot"], \
        "sorted, capped at DEFAULT_FAVORITES_CAP (4)"


def test_effective_favorites_prefers_stored_over_default(tmp_path):
    from spectra.services import device_preview as dp

    _write_categories(tmp_path, ["a", "b", "c"])
    assert dp.effective_favorite_ids() == ["a", "b", "c"], "no stored favourites — falls back"

    dp.save_state(dp.DevicePreviewState(favorite_virtual_ids=["c"]))
    assert dp.effective_favorite_ids() == ["c"], "his explicit choice overrides the default"


def test_empty_ground_truth_yields_empty_default(tmp_path):
    from spectra.services import device_preview as dp
    assert dp.default_favorite_ids() == []
    assert dp.effective_favorite_ids() == []


# ── 2. relay protocol, socket-free ───────────────────────────────────────

def test_active_event_wants_upstream_only_when_unpaused_and_has_favorites():
    from spectra.services import device_preview as dp

    relay = dp.DevicePreviewRelay()
    assert not relay._active_event.is_set(), "no favourites yet — nothing to subscribe to"

    relay.set_favorites(["a"])
    assert relay._active_event.is_set(), "favourites present, not paused — wants upstream"

    relay.pause()
    assert not relay._active_event.is_set(), "paused — must not want upstream regardless of favourites"

    relay.resume()
    assert relay._active_event.is_set(), "resumed — wants upstream again"

    relay.set_favorites([])
    assert not relay._active_event.is_set(), "favourites cleared — nothing to subscribe to"


def test_active_event_requires_a_viewer_even_when_unpaused_with_favorites():
    """OQ-7's demand-driven auto-pause: unpaused + favourites present is
    NOT enough on its own — a connected downstream viewer is a third,
    independent requirement, gated so a hidden tab (zero viewers) can
    genuinely stop the upstream feed without touching the sticky
    `paused` flag at all."""
    from spectra.services import device_preview as dp

    has_viewer = {"v": False}
    relay = dp.DevicePreviewRelay(has_viewers=lambda: has_viewer["v"])
    relay.set_favorites(["a"])
    assert not relay._active_event.is_set(), "no viewer yet — must not want upstream"

    has_viewer["v"] = True
    relay.viewers_changed()
    assert relay._active_event.is_set(), "a viewer connected — wants upstream"

    has_viewer["v"] = False
    relay.viewers_changed()
    assert not relay._active_event.is_set(), "last viewer left — must not want upstream"
    assert relay.paused is False, "viewer-driven auto-pause never touches the sticky pause flag"


async def _wait_until(predicate, timeout=3.0, interval=0.02):
    elapsed = 0.0
    while not predicate():
        await asyncio.sleep(interval)
        elapsed += interval
        if elapsed >= timeout:
            raise AssertionError(f"condition not met within {timeout}s")


# ── 3. API surface ────────────────────────────────────────────────────────

def test_api_favorites_status_pause_resume(tmp_path):
    _write_categories(tmp_path, ["a", "b"])

    from fastapi.testclient import TestClient
    from spectra.app import create_app
    from spectra.services import device_preview as dp

    client = TestClient(create_app())

    r = client.get("/api/device-preview/favorites")
    assert r.status_code == 200
    body = r.json()
    assert body["favorite_virtual_ids"] == []
    assert body["effective_virtual_ids"] == ["a", "b"]
    assert body["is_default"] is True

    r = client.put("/api/device-preview/favorites", json={"favorite_virtual_ids": ["b", "b", "a"]})
    assert r.status_code == 200
    body = r.json()
    assert body["favorite_virtual_ids"] == ["b", "a"], "de-duped, order preserved"
    assert body["is_default"] is False
    assert dp.relay._favorite_ids == ["b", "a"], "the live relay adopts the new list immediately"

    r = client.get("/api/device-preview/status")
    assert r.status_code == 200
    assert r.json()["paused"] is False

    r = client.post("/api/device-preview/pause")
    assert r.status_code == 200 and r.json()["paused"] is True
    assert dp.relay.paused is True
    assert dp.load_state().paused is True, "pause persists across a restart"

    r = client.post("/api/device-preview/resume")
    assert r.status_code == 200 and r.json()["paused"] is False
    assert dp.relay.paused is False


def test_ws_connect_and_disconnect_notify_the_relay_of_viewer_changes():
    """The /device-preview/ws endpoint IS the hidden-tab auto-pause signal
    (OQ-7) — connecting/disconnecting it must call relay.viewers_changed()
    so demand gets re-evaluated, not just fan the frame/status broadcast
    out. Spied rather than asserting on _active_event here, since the
    real upstream-drop proof lives in section 4 against a fake server."""
    from fastapi.testclient import TestClient
    from spectra.app import create_app
    from spectra.services import device_preview as dp

    calls = []
    orig = dp.relay.viewers_changed
    dp.relay.viewers_changed = lambda: calls.append(True) or orig()
    try:
        client = TestClient(create_app())
        with client.websocket_connect("/api/device-preview/ws") as ws:
            ws.receive_json()  # the immediate status push on connect
            assert calls == [True], "connect notifies the relay"
        assert calls == [True, True], "disconnect notifies the relay too"
    finally:
        dp.relay.viewers_changed = orig


# ── 5. THE 2026-08-16 CORRECTION — the in-process facade source ──────────
#
# The relay used to assume LedFX was always the writer. It isn't: whenever
# light ownership is "spectra" (his normal S3 operating state), the
# external LedFX process is deliberately stopped and SPECTRA's own
# in-process fx/ pipeline drives the devices instead — the original relay
# just sat on "reconnecting…" forever in that state. These tests build a
# REAL headless FxHost (fx.headless — a genuine render thread, not a mock)
# and prove the relay reads live frames off it with no websocket at all,
# held to the identical pause/genuine-stop bar as the LedFX path above.

from fx import headless as _headless
from fx import light_ownership as _lo
from fx.events import Event as _Event, VirtualUpdateEvent as _VirtualUpdateEvent

_ORIGINAL_OWNERSHIP_FILE = _lo.OWNERSHIP_FILE


@pytest.fixture
def _isolated_ownership(tmp_path):
    """Points fx.light_ownership at a tmp record so tests can set owner
    without touching this worktree's real storage/spectra/ownership.json —
    same pattern tests/test_spectra_activation_truth.py already uses."""
    _lo.OWNERSHIP_FILE = tmp_path / "ownership.json"
    yield
    _lo.OWNERSHIP_FILE = _ORIGINAL_OWNERSHIP_FILE


@pytest.fixture
def _restore_live_host():
    """dp._source_mode() reads spectra.services.live_host.live — a bare
    module-level singleton (same no-DI-seam shape as dp.relay itself,
    CLAUDE.md's documented pattern for fire_history/ambient_music_gate).
    These tests poke live.host directly rather than going through the full
    activate()/deactivate() handover machinery (irrelevant here — dummy
    devices need no ActivationGrant, fx/host.py's own docstring), but must
    still leave it exactly as found for every other test file sharing this
    process."""
    from spectra.services.live_host import live
    yield live
    live.host = None


async def _live_headless_host(tmp_path, *, virtual_id="preview-virtual",
                              pixel_count=12, rows=3):
    """A real FxHost with one dummy device/virtual running an actual
    render thread (fx.headless.start_headless_host + initial_effect —
    without it the virtual never activates and never fires
    Event.VIRTUAL_UPDATE at all)."""
    return await _headless.start_headless_host(
        str(tmp_path / "fx-live"),
        device_id=virtual_id, pixel_count=pixel_count, rows=rows,
        initial_effect={"type": "singleColor", "config": {"color": "#ff0000"}})


def test_source_mode_reads_the_ownership_record(tmp_path, _isolated_ownership, _restore_live_host):
    from spectra.services import device_preview as dp
    live = _restore_live_host

    assert dp._source_mode() == "none", \
        "missing record — the shipped default is released: nobody drives the room"

    _lo._save(_lo.OwnershipRecord(owner=_lo.SPECTRA))
    assert dp._source_mode() == "none", \
        "spectra owns on paper but her live stack isn't up — nothing to read frames off"

    live.host = object()  # stand-in: only `is not None` (live.active) matters here
    assert dp._source_mode() == "facade"

    live.host = None
    _lo._save(_lo.OwnershipRecord(owner=_lo.RELEASED))
    assert dp._source_mode() == "none", \
        "a released room has no writer, so there is nothing to read frames off"


def test_facade_relay_receives_real_frames_with_no_websocket(tmp_path, _isolated_ownership, _restore_live_host):
    """The core positive proof: a real render thread's real pixels reach
    the relay via Event.VIRTUAL_UPDATE alone — no upstream socket, no
    ws_url ever consulted."""
    from spectra.services import device_preview as dp
    live = _restore_live_host

    async def scenario():
        host = await _live_headless_host(tmp_path)
        live.host = host
        _lo._save(_lo.OwnershipRecord(owner=_lo.SPECTRA))
        try:
            received = []

            async def on_frame(payload):
                received.append(payload)

            relay = dp.DevicePreviewRelay(
                favorite_ids=["preview-virtual"], target_fps=100.0, on_frame=on_frame)
            relay.start()
            try:
                await _wait_until(lambda: relay.connected)
                await _wait_until(lambda: relay.frames_relayed >= 3)
                assert received, "frames actually reached on_frame, not just the counter"
                frame = received[0]
                assert frame["vis_id"] == "preview-virtual"
                assert frame["shape"] == [3, 4], "rows from the virtual's own config (12 px / 3 rows)"
                assert isinstance(frame["pixels"], str), \
                    "base64 interleaved rgb bytes — same compact wire shape LedFX's own " \
                    "default (transmission_mode=compressed) uses, not a JSON int list"
                decoded = base64.b64decode(frame["pixels"])
                assert len(decoded) == 12 * 3, "12 pixels x 3 channels, full resolution — no downsampling"
            finally:
                await relay.stop()
        finally:
            live.host = None
            await host.shutdown()

    _run(scenario())


def test_facade_pause_removes_the_listener_not_just_a_local_flag(tmp_path, _isolated_ownership, _restore_live_host):
    """THE KEY PROOF, facade edition: pause must remove the event listener
    from the live host's own registry (the in-process equivalent of a
    closed socket), proven by firing a frame DIRECTLY at the host's event
    bus while paused and showing it never reaches the relay at all — not
    merely that `connected` reads False."""
    from spectra.services import device_preview as dp
    live = _restore_live_host

    async def scenario():
        host = await _live_headless_host(tmp_path)
        live.host = host
        _lo._save(_lo.OwnershipRecord(owner=_lo.SPECTRA))
        try:
            relay = dp.DevicePreviewRelay(favorite_ids=["preview-virtual"], target_fps=100.0)
            relay.start()
            try:
                await _wait_until(lambda: relay.connected)
                await _wait_until(lambda: relay.frames_relayed >= 2)
                before = len(host.events._listeners.get(_Event.VIRTUAL_UPDATE, []))
                assert before >= 1, "the relay's own listener is registered on the real host"

                relay.pause()
                await _wait_until(lambda: relay.connected is False)
                after = len(host.events._listeners.get(_Event.VIRTUAL_UPDATE, []))
                assert after == before - 1, \
                    "the listener itself is gone from the host's registry, not just flagged off"

                frozen_received = relay.frames_received
                # Fire directly at the real bus — proves the callback is
                # genuinely unreachable, not merely idle.
                host.events.fire_event(_VirtualUpdateEvent(
                    "preview-virtual", np.zeros((12, 3))))
                await asyncio.sleep(0.2)
                assert relay.frames_received == frozen_received, \
                    "paused: a frame fired directly at the bus never reaches the relay"

                relay.resume()
                await _wait_until(lambda: relay.connected)
                await _wait_until(lambda: relay.frames_relayed > frozen_received)
            finally:
                await relay.stop()
        finally:
            live.host = None
            await host.shutdown()

    _run(scenario())


def test_facade_last_viewer_leaving_removes_the_listener_too(tmp_path, _isolated_ownership, _restore_live_host):
    """OQ-7's hidden-tab auto-pause, re-proven against the facade source:
    zero viewers must genuinely unsubscribe, never just stop rendering
    locally, and must never touch the sticky `paused` flag."""
    from spectra.services import device_preview as dp
    live = _restore_live_host

    async def scenario():
        host = await _live_headless_host(tmp_path)
        live.host = host
        _lo._save(_lo.OwnershipRecord(owner=_lo.SPECTRA))
        try:
            has_viewer = {"v": True}
            relay = dp.DevicePreviewRelay(
                favorite_ids=["preview-virtual"], target_fps=100.0,
                has_viewers=lambda: has_viewer["v"])
            relay.start()
            try:
                await _wait_until(lambda: relay.connected)
                await _wait_until(lambda: relay.frames_relayed >= 2)

                has_viewer["v"] = False
                relay.viewers_changed()
                await _wait_until(lambda: relay.connected is False)
                assert relay.paused is False, "auto-pause via zero viewers must not touch the sticky flag"

                frozen = relay.frames_relayed
                await asyncio.sleep(0.2)
                assert relay.frames_relayed == frozen

                has_viewer["v"] = True
                relay.viewers_changed()
                await _wait_until(lambda: relay.connected)
                await _wait_until(lambda: relay.frames_relayed > frozen)
            finally:
                await relay.stop()
        finally:
            live.host = None
            await host.shutdown()

    _run(scenario())


def test_status_reports_source(tmp_path, _isolated_ownership, _restore_live_host):
    from spectra.services import device_preview as dp

    relay = dp.DevicePreviewRelay()
    assert relay.status()["source"] == "none", "default record — released, nobody drives"

    _lo._save(_lo.OwnershipRecord(owner=_lo.SPECTRA))
    assert relay.status()["source"] == "none", "spectra owns but her live stack isn't up"


# ── 6. PREVIEW FRAME DELIVERY — the LedFX-ported single-slot mailbox ─────
# data/preview-skips-under-fast-motion/: his second "LedFX was better"
# report, after the payload-size fix (PR #143) didn't touch it. Proves the
# two properties device_preview.py's module docstring ports from
# ledfx/api/websocket.py's WebsocketConnection.send()/_sender(): a slow
# connection never sees concurrent sends and never gets handed a backlog
# (latest-value-wins coalescing), and a genuinely dead connection gets a
# real close() instead of the old broadcast()-timeout path's silent,
# unrecoverable strand (removed from the fan-out list, socket left open,
# the browser's onclose — its only reconnect trigger — never fires).

class _FakeSlowWebSocket:
    """Minimal duck-typed stand-in for FastAPI's WebSocket, exposing only
    what _PreviewFrameSender touches. Records delivery order/overlap and
    can inject a fixed send delay or a scripted failure to stand in for a
    congested/dead remote link without a real socket."""

    def __init__(self, delay_s: float = 0.0, fail_after: Optional[int] = None):
        self.delay_s = delay_s
        self.fail_after = fail_after
        self.sent: list[dict] = []
        self.closed = False
        self.overlap_detected = False
        self._busy = False
        self._send_count = 0

    async def send_json(self, payload):
        if self._busy:
            self.overlap_detected = True
        self._busy = True
        try:
            self._send_count += 1
            if self.fail_after is not None and self._send_count > self.fail_after:
                raise ConnectionResetError("simulated dead connection")
            await asyncio.sleep(self.delay_s)
            self.sent.append(payload)
        finally:
            self._busy = False

    async def close(self):
        self.closed = True


def test_frame_sender_never_overlaps_sends_and_coalesces_stale_frames():
    """The core LedFX-ported guarantee: a connection whose send is slower
    than the frame interval never sees two sends mid-flight at once, and
    only ever delivers the LATEST frame per vis_id — stale ones are
    dropped, not queued, so a slow client's backlog can never grow."""
    from spectra.services import device_preview as dp

    async def scenario():
        ws = _FakeSlowWebSocket(delay_s=0.05)
        sender = dp._PreviewFrameSender(ws)
        sender.start()
        try:
            for i in range(20):
                sender.submit({"type": "device_preview_frame", "vis_id": "v", "seq": i})
                await asyncio.sleep(0.005)
            await asyncio.sleep(0.3)
        finally:
            await sender.stop()

        assert not ws.overlap_detected, "two frames were mid-write on the same socket at once"
        assert 0 < len(ws.sent) <= 12, "a slow connection must shed stale frames, not queue all 20"
        assert ws.sent[-1]["seq"] == 19, "the LAST frame submitted must be the last one sent"
        assert sender.dropped_frames > 0, "coalescing must actually have discarded something"

    _run(scenario())


def test_frame_sender_closes_the_socket_on_genuine_failure():
    """A truly broken connection must get a REAL close() — the fix for the
    old broadcast()-timeout path silently removing a client from the
    fan-out list without ever closing its socket, leaving the browser's
    onclose (its only reconnect trigger) permanently unfired."""
    from spectra.services import device_preview as dp

    async def scenario():
        ws = _FakeSlowWebSocket(fail_after=0)
        sender = dp._PreviewFrameSender(ws)
        sender.start()
        try:
            sender.submit({"type": "device_preview_frame", "vis_id": "v", "seq": 0})
            await _wait_until(lambda: ws.closed, timeout=2.0)
        finally:
            await sender.stop()

        assert ws.closed, "a genuinely dead connection must be closed for real, not silently dropped"

    _run(scenario())


def test_frame_sender_does_not_evict_a_merely_slow_connection():
    """The false-eviction bug: the old SEND_DEADLINE_S=0.25s broadcast
    timeout tore down a connection whose send simply took longer than
    that — ordinary on a real remote link, nothing actually wrong.
    FRAME_SEND_TIMEOUT_S is generous specifically so this can't recur."""
    from spectra.services import device_preview as dp

    async def scenario():
        ws = _FakeSlowWebSocket(delay_s=0.4)  # past the OLD 0.25s deadline
        sender = dp._PreviewFrameSender(ws)
        sender.start()
        try:
            sender.submit({"type": "device_preview_frame", "vis_id": "v", "seq": 0})
            await _wait_until(lambda: len(ws.sent) == 1, timeout=2.0)
        finally:
            await sender.stop()

        assert not ws.closed, "a slow-but-succeeding send must not evict the client"
        assert ws.sent == [{"type": "device_preview_frame", "vis_id": "v", "seq": 0}]

    _run(scenario())


def test_preview_frame_hub_connect_disconnect_wires_one_sender_per_client():
    from spectra.services import device_preview as dp

    async def scenario():
        hub = dp.PreviewFrameHub()
        ws_a, ws_b = _FakeSlowWebSocket(), _FakeSlowWebSocket()
        hub.connect(ws_a)
        hub.connect(ws_b)
        assert hub.client_count() == 2

        hub.submit({"type": "device_preview_frame", "vis_id": "v", "seq": 1})
        await _wait_until(lambda: ws_a.sent and ws_b.sent)
        assert ws_a.sent[0]["seq"] == 1
        assert ws_b.sent[0]["seq"] == 1

        await hub.disconnect(ws_a)
        assert hub.client_count() == 1
        await hub.disconnect(ws_b)
        assert hub.client_count() == 0

    _run(scenario())


def test_ws_endpoint_wires_frame_hub_alongside_status_manager():
    """API-level proof that /device-preview/ws registers (and tears down)
    a frame_hub sender in step with preview_ws_manager, not just the
    status-broadcast list — otherwise frames would silently stop reaching
    a connected tab even though its status socket looked fine."""
    from fastapi.testclient import TestClient
    from spectra.app import create_app
    from spectra.services import device_preview as dp

    client = TestClient(create_app())
    assert dp.frame_hub.client_count() == 0
    with client.websocket_connect("/api/device-preview/ws") as ws:
        ws.receive_json()  # the immediate status push on connect
        assert dp.frame_hub.client_count() == 1
    assert dp.frame_hub.client_count() == 0
