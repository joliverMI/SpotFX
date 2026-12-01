"""THE PLAYER'S OWN CLOCK — the reader that runs inside his player's
container, and the lane that reads it.

Nothing here touches Docker, dbus, PulseAudio or his player. The reader is
a real module in this repo, so its discovery, its `pactl` parsing and its
position loop are exercised directly with fakes; the lane is exercised
through its `spawn` seam.

TWO SAFETY ASSERTIONS LIVE HERE and are the reason this file exists beyond
ordinary coverage:

  * the reader imports NOTHING from this repo — it runs in the player's
    container, where `spectra/` does not exist;
  * NEITHER the reader NOR the lane can play, pause, seek or skip. A
    timing instrument that could drive his music would be a different and
    much more dangerous thing.
"""
from __future__ import annotations

import asyncio
import json
import pathlib
import subprocess
import sys
import time

import pytest

from spectra import config as scfg
from spectra.services import player_clock as pc
from spectra.services import player_clock_reader as reader
from spectra.services import room_controls as rc

#: No MPRIS Player METHOD may ever be reachable through either module's own
#: objects. The property interface (`GetAll`) is a read; these are not.
_FORBIDDEN_PLAYER_METHODS = {
    "Play", "Pause", "PlayPause", "Next", "Previous", "Seek",
    "SetPosition", "Stop", "OpenUri",
}


class _AttrSpy:
    """Wraps `target`, recording the name of every attribute accessed on it
    — including one backed by a property — and forwarding to the real
    value. A behavioural stand-in for "what did the code under test touch",
    immune to how the implementation spells an access (unlike a source
    grep, which an alias or a rename can slip past)."""

    def __init__(self, target, calls):
        self._target = target
        self._calls = calls

    def __getattr__(self, name):
        self._calls.append(name)
        return getattr(self._target, name)


@pytest.fixture(autouse=True)
def _room(tmp_path, monkeypatch):
    monkeypatch.setattr(scfg, "ROOM_CONTROLS_FILE", tmp_path / "room_controls.json")
    rc.save_room_controls(rc.RoomControlState(player_clock_enabled=True))


def _pos(pos_ms, *, mono, status="Playing", trackid="/com/spotify/track/AAA",
         len_ms=200000.0, **over):
    body = {"k": "pos", "mono": mono, "pos_ms": pos_ms, "status": status,
            "trackid": trackid, "len_ms": len_ms, "read_us": 500.0, "seq": 1,
            "boundary": False}
    body.update(over)
    return body


# ── the two safety assertions ───────────────────────────────────────────
def test_reader_imports_standalone_outside_this_repo(tmp_path):
    """It runs in the player's container, where `spectra/`, `fx/` and this
    repo's root do not exist. Importing it as a standalone module from an
    empty directory, in isolated mode (`-I`: no PYTHONPATH, no user site,
    no cwd on `sys.path`), is the executable form of that guarantee — a
    real `import spectra` or `import fx` here raises `ModuleNotFoundError`
    exactly as it would in the container, regardless of any alias the
    import used."""
    script = pathlib.Path(reader.__file__)
    code = (
        "import importlib.util\n"
        f"spec = importlib.util.spec_from_file_location("
        f"'player_clock_reader', {str(script)!r})\n"
        "module = importlib.util.module_from_spec(spec)\n"
        "spec.loader.exec_module(module)\n"
        "print('OK')\n"
    )
    result = subprocess.run(
        [sys.executable, "-I", "-c", code],
        cwd=str(tmp_path), capture_output=True, text=True, timeout=10,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "OK"


def test_position_loop_only_ever_calls_getall():
    """The one dbus call this reader may make is a read. A spy standing in
    for the Properties proxy records every attribute `position_loop`
    touches on it, so a mutating call reached through any alias or any
    future refactor would show up here — not just one spelled exactly as a
    source scan expects."""
    calls: list[str] = []

    class _RealProps:
        def __init__(self):
            self.n = 0

        def GetAll(self, iface):
            self.n += 1
            track = "/com/spotify/track/A" if self.n < 3 else "/com/spotify/track/B"
            return {"Position": 1000 * self.n, "PlaybackStatus": "Playing",
                    "Metadata": {"mpris:trackid": track, "mpris:length": 9000}}

    import threading
    spy = _AttrSpy(_RealProps(), calls)
    reader.position_loop(spy, 1000.0, threading.Event(), iterations=4)
    assert calls == ["GetAll"] * 4
    assert not _FORBIDDEN_PLAYER_METHODS & set(calls)


def test_lane_spawn_seam_never_touches_a_player_method():
    """`player_clock.py` never holds a dbus object at all: it spawns a
    process (through the injectable `spawn` seam) and parses JSON off its
    stdout. A spy standing in for that process records every attribute the
    lane touches on it, proving the claim rather than assuming it from the
    absence of a `dbus` import."""
    now = time.monotonic()
    lines = [{"k": "hello", "bus": "unix:path=/tmp/dbus-X", "pid": 47,
              "device_name": "Serenity"}, _pos(5_000.0, mono=now)]
    calls: list[str] = []

    def spawn(argv):
        return _AttrSpy(_FakeProc(lines), calls)

    async def drive():
        await pc.run_reader_supervised(spawn=spawn, starts=1)

    asyncio.run(drive())
    assert not _FORBIDDEN_PLAYER_METHODS & set(calls)
    assert pc.state()["reader_starts"] == 1


# ── the reader, in isolation ────────────────────────────────────────────
def test_discover_bus_address_scans_proc(tmp_path):
    """Not pinned to one pid: the study found the address on pids 47-59 and
    NOT on the Spotify renderer, and a container restart renumbers
    everything."""
    for pid, env in ((str(7), b"HOME=/x\0PATH=/y\0"),
                     (str(42), b"HOME=/x\0DBUS_SESSION_BUS_ADDRESS=unix:path=/tmp/dbus-ZZ\0")):
        d = tmp_path / pid
        d.mkdir()
        (d / "environ").write_bytes(env)
    (tmp_path / "not-a-pid").mkdir()
    found = reader.discover_bus_address(str(tmp_path))
    assert found == ("unix:path=/tmp/dbus-ZZ", 42)


def test_discover_bus_address_none_when_absent(tmp_path):
    (tmp_path / "3").mkdir()
    (tmp_path / "3" / "environ").write_bytes(b"HOME=/x\0")
    assert reader.discover_bus_address(str(tmp_path)) is None


def test_discover_skips_unreadable(tmp_path):
    d = tmp_path / "9"
    d.mkdir()
    # No `environ` at all — the ordinary case in a multi-uid container.
    assert reader.discover_bus_address(str(tmp_path)) is None


def test_parse_sink_reads_the_live_latency_not_the_configured_one():
    """The whole point: `configured` is 200 000 µs and the live figure is
    not it. A parser that fell back to `configured` would hand the show the
    exact number this feature exists to stop anyone assuming."""
    payload = [{"name": "other", "state": "IDLE"},
               {"name": "spotify-out", "state": "RUNNING",
                "latency": {"actual": 88085.0, "configured": 200000.0}}]
    out = reader.parse_sink(payload, "spotify-out")
    assert out == {"name": "spotify-out", "actual_us": 88085.0,
                   "configured_us": 200000.0, "state": "RUNNING"}


def test_parse_sink_absent_is_absent_not_a_default():
    assert reader.parse_sink([], "spotify-out") is None
    assert reader.parse_sink([{"name": "spotify-out"}], "spotify-out") is None
    assert reader.parse_sink("nonsense", "spotify-out") is None
    assert reader.parse_sink(
        [{"name": "spotify-out", "latency": {"configured": 200000.0}}],
        "spotify-out") is None


def test_position_loop_emits_and_flags_the_boundary(monkeypatch):
    """A `mpris:trackid` change is flagged on the very next record — that
    flag is the song boundary, seen within one sample."""
    lines: list[dict] = []
    monkeypatch.setattr(reader, "emit", lines.append)

    class Props:
        def __init__(self):
            self.n = 0

        def GetAll(self, iface):
            self.n += 1
            track = "/com/spotify/track/A" if self.n < 3 else "/com/spotify/track/B"
            return {"Position": 1000 * self.n, "PlaybackStatus": "Playing",
                    "Metadata": {"mpris:trackid": track, "mpris:length": 9000}}

    import threading
    reader.position_loop(Props(), 1000.0, threading.Event(), iterations=4)
    assert [l["k"] for l in lines] == ["pos"] * 4
    assert [l["boundary"] for l in lines] == [False, False, True, False]
    assert lines[0]["pos_ms"] == 1.0
    assert lines[0]["len_ms"] == 9.0


def test_position_loop_stops_on_a_dead_bus(monkeypatch):
    """A failed property read ends the lane so the supervisor can
    rediscover the address, instead of spinning on a dead handle."""
    lines: list[dict] = []
    monkeypatch.setattr(reader, "emit", lines.append)

    class Props:
        def GetAll(self, iface):
            raise RuntimeError("bus gone")

    import threading
    reader.position_loop(Props(), 1000.0, threading.Event(), iterations=10)
    assert [l["k"] for l in lines] == ["err"]


# ── ingestion and the reading ───────────────────────────────────────────
def test_ingest_position_and_interpolation():
    now = time.monotonic()
    pc.ingest(_pos(10_000.0, mono=now), arrived_at=now)
    assert pc.position_ms(now) == pytest.approx(10_000.0)
    assert pc.position_ms(now + 0.1) == pytest.approx(10_100.0)
    assert pc.track_id() == "AAA"
    assert pc.is_playing() is True


def test_paused_position_never_advances():
    now = time.monotonic()
    pc.ingest(_pos(10_000.0, mono=now, status="Paused"), arrived_at=now)
    assert pc.position_ms(now + 0.15) == pytest.approx(10_000.0)
    assert pc.is_playing() is False


def test_stale_sample_refuses_rather_than_extrapolating():
    """Past the horizon it returns None and the caller uses today's path.
    Holding a stale MPRIS sample longer would reintroduce the one defect
    this module removes."""
    now = time.monotonic()
    pc.ingest(_pos(10_000.0, mono=now), arrived_at=now)
    assert pc.position_ms(now + pc.MAX_EXTRAPOLATION_S + 0.01) is None
    assert pc.ladder_state(now + pc.MAX_EXTRAPOLATION_S + 0.01) == pc.STATE_STALE


def test_position_is_clamped_to_the_songs_own_length():
    """His player pins Position at exactly `mpris:length` through a blended
    transition (measured: 2.00 s pinned, then the new track already
    8 697 ms in). Extrapolating through that pin would invent a position
    past the end of the song."""
    now = time.monotonic()
    pc.ingest(_pos(200_000.0, mono=now, len_ms=200_000.0), arrived_at=now)
    assert pc.position_ms(now + 0.15) == pytest.approx(200_000.0)
    assert pc.at_end() is True


def test_disabled_serves_no_position():
    now = time.monotonic()
    pc.ingest(_pos(10_000.0, mono=now), arrived_at=now)
    rc.save_room_controls(rc.RoomControlState(player_clock_enabled=False))
    assert pc.position_ms(now) is None
    assert pc.ladder_state(now) == pc.STATE_DISABLED


def test_boundary_is_recorded_with_its_position():
    now = time.monotonic()
    pc.ingest(_pos(200_000.0, mono=now, trackid="/com/spotify/track/OLD"),
              arrived_at=now)
    pc.ingest(_pos(8_697.0, mono=now + 0.05, trackid="/com/spotify/track/NEW"),
              arrived_at=now + 0.05)
    boundary = pc.last_boundary()
    assert boundary is not None
    assert pc.track_id_from(boundary.previous) == "OLD"
    assert pc.track_id_from(boundary.current) == "NEW"
    assert boundary.position_ms == pytest.approx(8_697.0)


def test_a_distrusted_container_clock_falls_back_to_our_own():
    """Measured skew is sub-millisecond, so a whole second can only mean a
    clock we do not understand — and an unvouched-for clock never becomes a
    timing authority."""
    now = time.monotonic()
    pc.ingest(_pos(10_000.0, mono=now - 50.0), arrived_at=now)
    assert pc.sample().stamp_source == "arrival"
    assert pc.sample().stamp == pytest.approx(now)
    assert abs(pc.state(now)["max_mono_skew_ms"]) > 1000


def test_malformed_records_record_nothing():
    now = time.monotonic()
    pc.ingest(_pos(10_000.0, mono=now), arrived_at=now)
    for bad in (None, "x", {}, {"k": "pos"}, {"k": "pos", "pos_ms": "x"},
                {"k": "pos", "pos_ms": -1, "mono": now},
                {"k": "pos", "pos_ms": float("nan"), "mono": now}):
        pc.ingest(bad, arrived_at=now)
    assert pc.position_ms(now) == pytest.approx(10_000.0)
    assert pc.state(now)["samples_seen"] == 1


def test_sink_reading_is_surfaced_and_never_defaulted():
    now = time.monotonic()
    assert pc.sink_latency_ms() is None
    pc.ingest({"k": "sink", "mono": now, "name": "spotify-out",
               "actual_us": 88085.0, "configured_us": 200000.0,
               "state": "RUNNING"}, arrived_at=now)
    assert pc.sink_latency_ms() == pytest.approx(88.085)
    body = pc.state(now)
    assert body["sink_configured_ms"] == 200.0
    assert body["sink_state"] == "RUNNING"


def test_hello_carries_the_players_own_device_name():
    pc.ingest({"k": "hello", "bus": "unix:path=/tmp/dbus-X", "pid": 47,
               "device_name": "Serenity"})
    assert pc.device_name() == "Serenity"
    assert pc.state()["bus_address"] == "unix:path=/tmp/dbus-X"


# ── the lane ────────────────────────────────────────────────────────────
def test_reader_argv_is_one_exec_with_no_player_method():
    argv = pc.reader_argv()
    assert argv[:4] == ["docker", "exec", "-i", "spotify"]
    assert argv[4:7] == ["python3", "-u", "-"]
    assert any(a.startswith("hz=") for a in argv)
    assert "spotify-out" in " ".join(argv)


class _FakeProc:
    def __init__(self, lines):
        self._lines = list(lines)

    @property
    def stdout(self):
        async def gen():
            for line in self._lines:
                yield (json.dumps(line) + "\n").encode()
        return gen()


def test_lane_ingests_then_drops_the_sample_when_the_reader_dies():
    """A dead reader's last sample is not a clock. Dropping it is what makes
    the fallback immediate rather than a horizon late."""
    now = time.monotonic()
    lines = [{"k": "hello", "bus": "unix:path=/tmp/dbus-X", "pid": 47,
              "device_name": "Serenity"},
             _pos(5_000.0, mono=now)]
    seen: list[list[str]] = []

    def spawn(argv):
        seen.append(argv)
        return _FakeProc(lines)

    async def drive():
        await pc.run_reader_supervised(spawn=spawn, starts=1)

    asyncio.run(drive())
    assert len(seen) == 1
    assert pc.state()["reader_starts"] == 1
    # The lane returned because the fake's stdout ended: the sample is gone.
    assert pc.position_ms() is None


def test_lane_idles_while_disabled():
    rc.save_room_controls(rc.RoomControlState(player_clock_enabled=False))
    calls: list = []

    async def drive():
        # One lap with a zero sleep so the test does not wait the backoff.
        import spectra.services.player_clock as module
        original = asyncio.sleep

        async def no_sleep(_seconds):
            await original(0)

        module.asyncio.sleep = no_sleep  # type: ignore[assignment]
        try:
            await pc.run_reader_supervised(spawn=lambda argv: calls.append(argv),
                                           starts=1)
        finally:
            module.asyncio.sleep = original  # type: ignore[assignment]

    asyncio.run(drive())
    assert calls == []


def test_unparsable_lines_never_kill_the_lane():
    now = time.monotonic()

    class Proc:
        @property
        def stdout(self):
            async def gen():
                yield b"not json\n"
                yield b"\n"
                yield (json.dumps(_pos(1_234.0, mono=now)) + "\n").encode()
            return gen()

    asyncio.run(pc.run_reader_supervised(spawn=lambda argv: Proc(), starts=1))
    assert pc.state()["samples_seen"] == 1


# ── the two pins his blended playlist actually produces ─────────────────
def test_a_song_start_pin_is_recorded_as_a_stall_not_hidden():
    """MEASURED on the playlist he gave: his player flips the trackid and
    then holds `Position = 0` with `PlaybackStatus = Playing` for 0.20 s,
    2.20 s and 6.90 s on three different transitions before the position
    starts advancing. The flip is when the player changed its mind; the
    first advance is when the song actually began."""
    now = time.monotonic()
    pc.ingest(_pos(190_000.0, mono=now, trackid="/com/spotify/track/OLD"),
              arrived_at=now)
    pc.ingest(_pos(0.0, mono=now + 0.05, trackid="/com/spotify/track/NEW"),
              arrived_at=now + 0.05)
    # Held at 0 for six seconds while `Playing`.
    for i in range(1, 121):
        at = now + 0.05 + i * 0.05
        pc.ingest(_pos(0.0, mono=at, trackid="/com/spotify/track/NEW"),
                  arrived_at=at)
    held = pc.last_boundary()
    assert held.advanced_at is None
    assert held.stall_ms() is None
    assert pc.stalled() is True
    # Then it moves.
    at = now + 0.05 + 121 * 0.05
    pc.ingest(_pos(63.0, mono=at, trackid="/com/spotify/track/NEW"),
              arrived_at=at)
    boundary = pc.last_boundary()
    assert boundary.advanced_at == pytest.approx(at)
    assert boundary.stall_ms() == pytest.approx(6000.0, abs=100.0)
    assert boundary.advanced_from_ms == pytest.approx(0.0)
    assert pc.stalled() is False
    body = pc.state(at)
    assert body["last_boundary"]["stall_ms"] == pytest.approx(6000.0, abs=100.0)


def test_the_end_pin_also_reads_as_stalled():
    """The other shape, measured on the same playlist: the OLD track pinned
    at exactly `mpris:length` for 2.00 s while the next song's audio was
    already running underneath."""
    now = time.monotonic()
    pc.ingest(_pos(200_000.0, mono=now, len_ms=200_000.0), arrived_at=now)
    assert pc.at_end() is True
    assert pc.stalled() is True


def test_a_pause_rewind_is_served_as_the_truth_not_ratcheted():
    """MEASURED, 2026-12-01, three pauses on his own player: the position
    jumps BACKWARDS on Pause, by 975 ms, 922 ms and 63 ms — the player
    discarding audio it had buffered but not yet played out. Resume then
    continues smoothly FROM the rewound value (192 996 -> 193 046 in one
    50 ms sample; 8 065 -> 8 099), so the rewound number is the truth about
    where playback will pick up.

    Nothing ratchets it forward. A monotonic guard here would hold a
    position up to a second past where the audio will actually resume,
    which is worse than the jump it would hide. The jump reaches the clock
    within one sample instead of within up to 10 s of paused Web API
    polling, which is the improvement, not a new hazard."""
    now = time.monotonic()
    pc.ingest(_pos(193_971.0, mono=now, len_ms=196_306.0), arrived_at=now)
    assert pc.position_ms(now) == pytest.approx(193_971.0)
    pc.ingest(_pos(192_996.0, mono=now + 0.05, status="Paused",
                   len_ms=196_306.0), arrived_at=now + 0.05)
    assert pc.position_ms(now + 0.05) == pytest.approx(192_996.0)
    # Resume continues from there, not from where it was before the pause.
    pc.ingest(_pos(193_046.0, mono=now + 9.0, len_ms=196_306.0),
              arrived_at=now + 9.0)
    assert pc.position_ms(now + 9.0) == pytest.approx(193_046.0)
