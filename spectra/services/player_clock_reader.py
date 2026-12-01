"""THE READER THAT RUNS INSIDE HIS PLAYER'S CONTAINER — and nothing else.

This file is the ONE copy of the program `spectra/services/player_clock.py`
pipes into `docker exec -i <container> python3 -u -`. It is a real module in
this repo (not a string literal) so it can be linted, imported and tested;
it is piped in rather than copied so there is nothing to install, nothing to
clean up, and NO REBUILD OR RESTART OF THE LIVE PLAYER (the decisive
practical constraint — `mpris_to_ledfx.py` is COPY-ed into that image, so
editing the in-container bridge would have meant rebuilding and restarting
his live Spotify client; data/spotify-visual-timing/report.md §4 step 1).

THEREFORE: STDLIB + `dbus` ONLY. It runs in the player's container, not in
this process, so it may not import anything from `spectra/`, `fx/` or the
repo root — `tests/test_player_clock.py` asserts that. Keep it that way.

WHAT IT READS, AND WHY EACH ONE
--------------------------------
  Position        the player's own playhead, microseconds, 1 ms resolution.
                  THE WHOLE POINT: the Web API's `progress_ms` arrives on a
                  5 s poll and is interpolated forward for up to 5 s; this
                  is the number the player itself is playing from, read in
                  ~0.5 ms.
  PlaybackStatus  Playing / Paused / Stopped — so a stopped clock is known
                  to be stopped rather than extrapolated.
  mpris:trackid   `/com/spotify/track/<id>`. A CHANGE IN THIS IS THE SONG
                  BOUNDARY, seen within one sample instead of within the
                  Web API's 500 ms burst (or its 5 s ordinary poll). It is
                  NOT used as the song's identity — the Web API stays the
                  authority for that (it alone knows the context, the
                  playlist and the queue).
  sink latency    `pactl --format=json list sinks`, the player's own output
                  sink. The ONE un-instrumented delay between the position
                  above and the governor's measuring point (measured
                  24-164 ms and wandering, against a configured 200 ms).

THE BUS ADDRESS IS DISCOVERED, NEVER ASSUMED. The container's main process
is `dbus-run-session`, so the session bus address exists only in the
RUNTIME environment of the processes it started — it is not in the image's
`Config.Env`, and a `docker exec` therefore does NOT inherit it (verified
live 2026-12-01: `docker exec spotify sh -c 'echo $DBUS_SESSION_BUS_ADDRESS'`
prints nothing). `discover_bus_address()` scans `/proc/*/environ` for it,
which is why rediscovery is free: a reader restart re-scans, so a container
restart that moved the socket is picked up without anything to configure.

ONE LINE OF JSON PER RECORD on stdout, each with its own `k` kind:

    {"k":"hello","bus":...,"pid":...,"mono":...,"wall":...,"sink":...}
    {"k":"pos","mono":...,"pos_ms":...,"status":...,"trackid":...,
     "len_ms":...,"read_us":...,"seq":...}
    {"k":"sink","mono":...,"name":...,"actual_us":...,"configured_us":...,
     "state":...}
    {"k":"err","mono":...,"where":...,"msg":...}

`mono` is `time.monotonic()` INSIDE the container, which on this host is
the SAME system-wide CLOCK_MONOTONIC the reading process uses (Docker does
not put containers in a time namespace by default). The consumer verifies
that rather than trusting it: it compares `mono` against its own clock at
arrival and refuses to use the container stamp if the two disagree by more
than a bounded amount (`player_clock.MONO_SKEW_LIMIT_S`).

`mono` on a `pos` record is the MIDPOINT of the read (`(t0+t1)/2`), not its
start or its end, and `read_us` is the read's own duration — so a consumer
can bound how stale the number is instead of guessing.

NOTHING HERE WRITES, SEEKS, PLAYS, PAUSES OR CHANGES A TRACK. It is a read
loop with no code path that calls a Player method. Driving his player for a
test is a deliberate, separate, human-announced act and it is deliberately
not possible from this file.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time

# Defaults; the launcher overrides them through argv (see main()).
DEFAULT_BUS_NAME = "org.mpris.MediaPlayer2.spotify"
DEFAULT_SINK = "spotify-out"
DEFAULT_POS_HZ = 20.0
DEFAULT_SINK_PERIOD_S = 1.0

MPRIS_PATH = "/org/mpris/MediaPlayer2"
PLAYER_IFACE = "org.mpris.MediaPlayer2.Player"
PROPS_IFACE = "org.freedesktop.DBus.Properties"

_out_lock = threading.Lock()


def emit(record: dict) -> None:
    """One JSON object, one line, flushed. Locked because the sink lane runs
    on its own thread — two interleaved writes would produce a line no
    consumer could parse, and the consumer is deliberately strict."""
    line = json.dumps(record, separators=(",", ":"))
    with _out_lock:
        sys.stdout.write(line + "\n")
        sys.stdout.flush()


def discover_bus_address(proc_root: str = "/proc") -> "tuple[str, int] | None":
    """The session bus address, read out of a live process's own
    environment. Returns (address, pid) or None.

    Scans every READABLE `/proc/<pid>/environ` and takes the first
    `DBUS_SESSION_BUS_ADDRESS`. Deliberately not pinned to one pid: the
    study found it on pids 47-59 but NOT on the Spotify renderer itself,
    and a container restart renumbers everything — a scan has nothing to
    get out of date. Unreadable entries are skipped, not reported: in a
    container with several uids most `/proc` entries are simply not ours.
    """
    try:
        names = sorted(
            (n for n in os.listdir(proc_root) if n.isdigit()),
            key=int,
        )
    except OSError:
        return None
    own = str(os.getpid())
    for name in names:
        if name == own:
            # Our own environment is the one place the address is NOT, and
            # finding it there would mean we inherited it rather than
            # discovered it.
            continue
        path = os.path.join(proc_root, name, "environ")
        try:
            with open(path, "rb") as handle:
                blob = handle.read()
        except OSError:
            continue
        for entry in blob.split(b"\0"):
            if entry.startswith(b"DBUS_SESSION_BUS_ADDRESS="):
                try:
                    value = entry.split(b"=", 1)[1].decode("utf-8", "replace")
                except Exception:
                    continue
                if value:
                    return value, int(name)
    return None


def parse_sink(payload: object, sink_name: str) -> "dict | None":
    """`pactl --format=json list sinks` → the one sink's latency, in µs.

    Pure, so the whole shape is testable without PulseAudio. `None` when
    the sink is absent or carries no latency block — an absent reading is
    reported as absent; it is never defaulted to the configured value,
    because the configured value is exactly the number this reader exists
    to stop anyone from assuming (measured 24-164 ms against a configured
    200 ms).
    """
    if not isinstance(payload, list):
        return None
    for sink in payload:
        if not isinstance(sink, dict) or sink.get("name") != sink_name:
            continue
        latency = sink.get("latency")
        if not isinstance(latency, dict):
            return None
        actual = latency.get("actual")
        configured = latency.get("configured")
        if not isinstance(actual, (int, float)):
            return None
        return {
            "name": sink_name,
            "actual_us": float(actual),
            "configured_us": (float(configured)
                              if isinstance(configured, (int, float)) else None),
            "state": str(sink.get("state") or ""),
        }
    return None


def read_sink_once(sink_name: str, runner=None) -> "dict | None":
    """One `pactl` read. `runner` is the injectable seam the tests use."""
    run = runner or (lambda argv: subprocess.run(
        argv, capture_output=True, timeout=5.0).stdout)
    try:
        raw = run(["pactl", "--format=json", "list", "sinks"])
    except Exception as exc:
        emit({"k": "err", "mono": time.monotonic(), "where": "pactl",
              "msg": f"{type(exc).__name__}: {exc}"[:200]})
        return None
    try:
        payload = json.loads(raw)
    except Exception as exc:
        emit({"k": "err", "mono": time.monotonic(), "where": "pactl-json",
              "msg": f"{type(exc).__name__}: {exc}"[:200]})
        return None
    return parse_sink(payload, sink_name)


def _sink_loop(sink_name: str, period_s: float, stop: threading.Event) -> None:
    """The sink lane, on its own thread so a ~10-30 ms `pactl` subprocess
    never puts a hiccup in the 20 Hz position cadence."""
    while not stop.is_set():
        reading = read_sink_once(sink_name)
        if reading is not None:
            reading["k"] = "sink"
            reading["mono"] = time.monotonic()
            emit(reading)
        stop.wait(period_s)


def _as_int(value) -> "int | None":
    try:
        return int(value)
    except Exception:
        return None


def position_loop(props, hz: float, stop: threading.Event,
                  iterations: "int | None" = None) -> None:
    """The position lane. One `GetAll` per sample: the study measured a
    whole `GetAll` of the Player interface at 0.35-0.59 ms, so splitting it
    into separate `Get` calls would cost MORE round trips for the same
    information and would also let Position and Metadata come from two
    different instants — which is the one pairing this reader must not get
    wrong (a position attributed to the wrong song is worse than no
    position at all).

    THE BOUNDARY IS DETECTED HERE, not inferred downstream: a change in
    `mpris:trackid` between two samples is emitted on the very next record,
    so the consumer learns of it within one sample period rather than
    within the Web API's burst window.
    """
    period = 1.0 / max(1.0, float(hz))
    seq = 0
    last_trackid = None
    next_at = time.monotonic()
    while not stop.is_set() and (iterations is None or seq < iterations):
        t0 = time.monotonic()
        try:
            props_all = props.GetAll(PLAYER_IFACE)
        except Exception as exc:
            emit({"k": "err", "mono": t0, "where": "getall",
                  "msg": f"{type(exc).__name__}: {exc}"[:200]})
            # A failed property read is fatal for this lane: the bus is
            # gone or the player vanished. Exiting lets the supervisor
            # rediscover the address instead of spinning on a dead handle.
            return
        t1 = time.monotonic()
        meta = props_all.get("Metadata") or {}
        trackid = meta.get("mpris:trackid")
        trackid = str(trackid) if trackid is not None else None
        seq += 1
        emit({
            "k": "pos",
            "mono": (t0 + t1) / 2.0,
            "pos_ms": (_as_int(props_all.get("Position")) or 0) / 1000.0,
            "status": str(props_all.get("PlaybackStatus") or ""),
            "trackid": trackid,
            "len_ms": ((_as_int(meta.get("mpris:length")) or 0) / 1000.0
                       if meta.get("mpris:length") is not None else None),
            "read_us": round((t1 - t0) * 1e6, 1),
            "seq": seq,
            "boundary": bool(seq > 1 and trackid != last_trackid),
        })
        last_trackid = trackid
        next_at += period
        delay = next_at - time.monotonic()
        if delay < -period:
            # Fell a whole period behind (a stalled bus, a descheduled
            # container): re-anchor rather than burst to catch up, so the
            # cadence stays a cadence.
            next_at = time.monotonic()
        elif delay > 0:
            stop.wait(delay)


def main(argv: "list[str] | None" = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    opts = {}
    for item in argv:
        if "=" in item:
            key, _, value = item.partition("=")
            opts[key.lstrip("-")] = value
    bus_name = opts.get("bus-name", DEFAULT_BUS_NAME)
    sink_name = opts.get("sink", DEFAULT_SINK)
    try:
        hz = float(opts.get("hz", DEFAULT_POS_HZ))
    except ValueError:
        hz = DEFAULT_POS_HZ
    try:
        sink_period = float(opts.get("sink-period", DEFAULT_SINK_PERIOD_S))
    except ValueError:
        sink_period = DEFAULT_SINK_PERIOD_S

    found = discover_bus_address()
    if found is None:
        sys.stderr.write("player_clock_reader: no DBUS_SESSION_BUS_ADDRESS "
                         "in any readable /proc/*/environ\n")
        return 2
    address, pid = found

    try:
        import dbus  # type: ignore
    except Exception as exc:  # pragma: no cover - container-side only
        sys.stderr.write(f"player_clock_reader: no dbus binding: {exc}\n")
        return 3

    try:
        connection = dbus.bus.BusConnection(address)
        obj = connection.get_object(bus_name, MPRIS_PATH)
        props = dbus.Interface(obj, PROPS_IFACE)
    except Exception as exc:  # pragma: no cover - container-side only
        sys.stderr.write(f"player_clock_reader: connect failed: {exc}\n")
        return 4

    # DEVICE_NAME is the container's OWN Spotify Connect name ("Serenity"
    # here) and it is in the image environment, so a `docker exec` has it.
    # Reporting it is what lets the consumer gate on "is the music actually
    # coming out of the player I am reading?" without a second setting that
    # could disagree with the container.
    emit({"k": "hello", "bus": address, "pid": pid, "mono": time.monotonic(),
          "wall": time.time(), "sink": sink_name, "hz": hz,
          "bus_name": bus_name, "device_name": os.environ.get("DEVICE_NAME", "")})

    stop = threading.Event()
    sink_thread = threading.Thread(
        target=_sink_loop, args=(sink_name, sink_period, stop), daemon=True)
    sink_thread.start()
    try:
        position_loop(props, hz, stop)
    finally:
        stop.set()
    return 0


if __name__ == "__main__":  # pragma: no cover - container-side entrypoint
    sys.exit(main())
