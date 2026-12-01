#!/usr/bin/env python3
"""THE LIVE INSTRUMENT — record every term of the speaker clock at once, so
the error budget is measured rather than argued about.

READ-ONLY, AND DELIBERATELY UNABLE TO DRIVE HIS PLAYER. It starts the
in-container reader (`spectra/services/player_clock_reader.py`, which has no
code path that plays, pauses, seeks or skips) and polls four read surfaces.
There is no `--play`, no MPRIS method call and no Web API call anywhere in
this file: playing his music is a physical act that is announced and done by
hand, never a side effect of an instrument.

    python3 scripts/measure_player_clock.py --seconds 1800 --out run.jsonl

WHAT IT RECORDS, AND FROM WHERE

  the player        `pos` / `sink` records from the in-container reader:
                    MPRIS Position (1 ms, ~0.5 ms per read), PlaybackStatus,
                    mpris:trackid, and the player's own output-sink latency.
  the governor      `GET {river}/offset` — `effects_fire_later_by_ms`, the
                    source-side buffer SPECTRA already mirrors.
  snapcast          `Server.GetStatus` over the HTTP JSON-RPC — the Spotify
                    stream's own `buffer` (1000 ms) and the "Effects Host"
                    client's own latency (150 ms). READ, not assumed: they
                    are constants only until he changes one.
  SPECTRA           `GET /spectra/api/engine/status` — the bridge's Web-API
                    position, its `shape_offset_ms` (the xcorr lock), the
                    show clock, and the known-buffer state block.

Each sample is one JSON line. Nothing is aggregated here: `scripts/
report_player_clock.py` does the arithmetic, so a run can be re-analysed
without being re-taken.

NO SPOTIFY WEB API REQUEST IS MADE BY THIS SCRIPT. It reads SpotFX's own
already-polled state through SPECTRA's status route; the Web API cadence it
observes is whatever SpotFX was already doing.
"""
from __future__ import annotations

import argparse
import json
import pathlib
import subprocess
import sys
import threading
import time
import urllib.request

REPO = pathlib.Path(__file__).resolve().parent.parent
READER = REPO / "spectra" / "services" / "player_clock_reader.py"

DEFAULT_RIVER = "http://127.0.0.1:8097"
DEFAULT_SNAPCAST = "http://127.0.0.1:1780/jsonrpc"
DEFAULT_SPECTRA = "http://127.0.0.1:8010/spectra/api/engine/status"


def _get_json(url: str, timeout: float = 4.0):
    with urllib.request.urlopen(url, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _rpc(url: str, method: str, timeout: float = 4.0):
    body = json.dumps({"id": 1, "jsonrpc": "2.0", "method": method}).encode()
    req = urllib.request.Request(
        url, data=body, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def snapcast_terms(url: str) -> dict:
    """The Spotify stream's buffer and the Effects Host client's latency,
    in ms, exactly as snapserver reports them."""
    data = _rpc(url, "Server.GetStatus")
    server = data["result"]["server"]
    out: dict = {"stream_buffer_ms": None, "effects_host_latency_ms": None,
                 "stream_status": None}
    for stream in server.get("streams", []):
        if stream.get("id") == "Spotify":
            query = (stream.get("uri") or {}).get("query") or {}
            try:
                out["stream_buffer_ms"] = int(query.get("buffer"))
            except (TypeError, ValueError):
                pass
            out["stream_status"] = stream.get("status")
    for group in server.get("groups", []):
        for client in group.get("clients", []):
            name = (client.get("config") or {}).get("name") or \
                   (client.get("host") or {}).get("name")
            if name == "Effects Host":
                out["effects_host_latency_ms"] = (client.get("config") or {}).get("latency")
                out["effects_host_connected"] = bool(client.get("connected"))
    return out


class Writer:
    def __init__(self, path: pathlib.Path) -> None:
        self._handle = path.open("a")
        self._lock = threading.Lock()

    def write(self, record: dict) -> None:
        line = json.dumps(record, separators=(",", ":"))
        with self._lock:
            self._handle.write(line + "\n")
            self._handle.flush()

    def close(self) -> None:
        self._handle.close()


def reader_lane(container: str, hz: float, sink: str, sink_period: float,
                writer: Writer, stop: threading.Event) -> None:
    """The in-container reader, restarted with backoff for as long as the
    run lasts. Each line is stamped with the HOST's own monotonic clock at
    arrival (`host_mono`) beside the container's own `mono`, so the two can
    be compared instead of assumed equal."""
    backoff = 1.0
    while not stop.is_set():
        with READER.open("rb") as program:
            proc = subprocess.Popen(
                ["docker", "exec", "-i", container, "python3", "-u", "-",
                 f"hz={hz}", f"sink={sink}", f"sink-period={sink_period}"],
                stdin=program, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, text=True)
        writer.write({"k": "reader_start", "host_mono": time.monotonic(),
                      "wall": time.time()})
        backoff = 1.0
        assert proc.stdout is not None
        for line in proc.stdout:
            if stop.is_set():
                break
            line = line.strip()
            if not line:
                continue
            try:
                record = json.loads(line)
            except Exception:
                writer.write({"k": "reader_badline", "raw": line[:300],
                              "host_mono": time.monotonic()})
                continue
            record["host_mono"] = time.monotonic()
            writer.write(record)
        try:
            proc.terminate()
            err = (proc.stderr.read() if proc.stderr else "")[:500]
        except Exception:
            err = ""
        writer.write({"k": "reader_stop", "host_mono": time.monotonic(),
                      "stderr": err})
        if stop.is_set():
            return
        stop.wait(backoff)
        backoff = min(30.0, backoff * 2)


def poll_lane(name: str, fn, period_s: float, writer: Writer,
              stop: threading.Event) -> None:
    while not stop.is_set():
        record = {"k": name, "host_mono": time.monotonic(), "wall": time.time()}
        try:
            record["v"] = fn()
        except Exception as exc:
            record["err"] = f"{type(exc).__name__}: {exc}"[:200]
        writer.write(record)
        stop.wait(period_s)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--seconds", type=float, default=600.0)
    ap.add_argument("--out", required=True)
    ap.add_argument("--container", default="spotify")
    ap.add_argument("--sink", default="spotify-out")
    ap.add_argument("--hz", type=float, default=20.0)
    ap.add_argument("--sink-period", type=float, default=1.0)
    ap.add_argument("--river", default=DEFAULT_RIVER)
    ap.add_argument("--snapcast", default=DEFAULT_SNAPCAST)
    ap.add_argument("--spectra", default=DEFAULT_SPECTRA)
    ap.add_argument("--river-period", type=float, default=2.0)
    ap.add_argument("--snapcast-period", type=float, default=10.0)
    ap.add_argument("--spectra-period", type=float, default=1.0)
    args = ap.parse_args(argv)

    out = pathlib.Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    writer = Writer(out)
    writer.write({"k": "run_start", "wall": time.time(),
                  "host_mono": time.monotonic(), "argv": vars(args)})

    stop = threading.Event()
    lanes = [
        threading.Thread(target=reader_lane, daemon=True, args=(
            args.container, args.hz, args.sink, args.sink_period, writer, stop)),
        threading.Thread(target=poll_lane, daemon=True, args=(
            "river", lambda: _get_json(args.river.rstrip("/") + "/offset"),
            args.river_period, writer, stop)),
        threading.Thread(target=poll_lane, daemon=True, args=(
            "snapcast", lambda: snapcast_terms(args.snapcast),
            args.snapcast_period, writer, stop)),
        threading.Thread(target=poll_lane, daemon=True, args=(
            "spectra", lambda: _get_json(args.spectra),
            args.spectra_period, writer, stop)),
    ]
    for lane in lanes:
        lane.start()
    deadline = time.monotonic() + args.seconds
    try:
        while time.monotonic() < deadline:
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    stop.set()
    time.sleep(0.5)
    writer.write({"k": "run_end", "wall": time.time(),
                  "host_mono": time.monotonic()})
    writer.close()
    sys.stderr.write(f"measure_player_clock: wrote {out}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
