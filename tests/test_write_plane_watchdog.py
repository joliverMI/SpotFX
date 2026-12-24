"""systemd watchdog gating — the sd_notify pings and their cessation.

A real AF_UNIX datagram socket stands in for systemd's $NOTIFY_SOCKET so
these assert the actual pings, not a mock. Covered:

  1. a tick pings WATCHDOG=1;
  2. ping cessation on task death — pings originate solely from the
     supervised task, so cancelling it stops them by construction;
  3. the supervisor keeps ticking after a crashing tick;
  4. sd_notify is a silent no-op without $NOTIFY_SOCKET (dark-compatible).

The composite write-plane liveness predicate these tests used to drive —
gate_reset/deadline counters and completion age off api/ledfx_client's
health snapshot — went with the separate LedFX program it watched: with
SPECTRA the only world, this process never owns the room, so every signal
in that predicate was permanently excused and it could only read healthy
(services/write_plane_watchdog.py's own docstring).

All tests drive their own loop via asyncio.run(); no live access anywhere.
"""
from __future__ import annotations

import asyncio
import importlib
import socket

import pytest


@pytest.fixture()
def wp():
    """Fresh services.write_plane_watchdog per test."""
    import services.write_plane_watchdog as mod
    importlib.reload(mod)
    return mod


@pytest.fixture()
def notify_socket(tmp_path, monkeypatch):
    """A real AF_UNIX datagram socket exported as $NOTIFY_SOCKET; returns a
    drain() that collects every datagram received so far."""
    path = tmp_path / "notify.sock"
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
    sock.bind(str(path))
    sock.setblocking(False)
    monkeypatch.setenv("NOTIFY_SOCKET", str(path))

    def drain() -> list[bytes]:
        out = []
        while True:
            try:
                out.append(sock.recv(4096))
            except BlockingIOError:
                return out

    yield drain
    sock.close()


def test_tick_pings(wp, notify_socket):
    wp._tick()
    wp._tick()
    assert notify_socket() == [b"WATCHDOG=1", b"WATCHDOG=1"]


def test_ping_cessation_when_the_task_dies(wp, notify_socket):
    """Structural: WATCHDOG=1 is sent only from the supervised task's tick, so
    the task dying stops the pings by construction — nothing else can keep the
    watchdog fed. READY=1 is the Type=notify startup handshake."""

    async def run():
        wp.TICK_S = 0.05
        task = asyncio.create_task(wp.run_supervised())
        await asyncio.sleep(0.18)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        during = notify_socket()
        assert during[0] == b"READY=1"
        assert during.count(b"WATCHDOG=1") >= 2
        await asyncio.sleep(0.2)
        assert notify_socket() == [], "pings must stop when the task is dead"

    asyncio.run(run())


def test_supervisor_retries_after_tick_crash(wp, notify_socket, monkeypatch):
    """A transiently-crashing tick misses its ping but the supervisor keeps
    the task alive; a later healthy tick pings again (systemd tolerates 2
    missed ticks via WatchdogSec=90)."""

    async def run():
        wp.TICK_S = 0.05
        real_tick, calls = wp._tick, []

        def flaky():
            calls.append(1)
            if len(calls) == 1:
                raise RuntimeError("boom")
            real_tick()

        monkeypatch.setattr(wp, "_tick", flaky)
        task = asyncio.create_task(wp.run_supervised())
        await asyncio.sleep(0.18)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        assert len(calls) >= 3, "supervisor must keep ticking after a crash"

    asyncio.run(run())
    assert notify_socket().count(b"WATCHDOG=1") >= 1


def test_sd_notify_noop_without_socket(wp, monkeypatch):
    monkeypatch.delenv("NOTIFY_SOCKET", raising=False)
    assert wp.sd_notify("WATCHDOG=1") is False   # dark-compatible: silent no-op
