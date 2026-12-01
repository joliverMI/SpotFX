#!/usr/bin/env python3
"""THE ERROR BUDGET — read a `measure_player_clock.py` run and print what
each part of the timing chain actually contributes, before and after.

    python3 scripts/report_player_clock.py run.jsonl [--lock-history PATH]

Pure analysis: it reads files and prints numbers. No live access, no
network, nothing started. A run can therefore be re-analysed as often as
the arithmetic changes without being re-taken.

WHAT IT DECOMPOSES, and why the decomposition is the honest answer rather
than one "after" figure:

  the source clock   How far the Web API position SPECTRA runs on today
                     sits from the player's own position, and — the part
                     that matters — how much that difference MOVES. The
                     mean is a bias the calibration removes by
                     construction; its VARIATION is error that nothing
                     removes today and that the player's own clock removes
                     entirely.
  the player's clock Its own residual against a straight line, per song:
                     the floor the new clock cannot beat.
  the sink           Its spread, and its correlation with the player's
                     position residual. A correlation near zero is the
                     measurement that says the sink's buffer is NOT part of
                     the delay and must not be added.
  the path delay     river + snapserver + Effects Host, and how far it
                     moves WITHIN one song — the drift the xcorr lock
                     chases at most twice a play and that the applied delta
                     removes at once.
  the boundary       The player's `mpris:trackid` flip against SpotFX's own
                     URI change, per transition.
  today's spread     From `storage/lock_history.json` when given: the
                     same-song offset spread that is the number all of this
                     is measured against.
"""
from __future__ import annotations

import argparse
import bisect
import json
import pathlib
import statistics as st
from collections import OrderedDict


def _quant(values, q):
    rows = sorted(values)
    if not rows:
        return None
    index = min(len(rows) - 1, max(0, int(q * len(rows))))
    return rows[index]


def _fmt(value, unit="ms", places=1):
    if value is None:
        return "n/a"
    return f"{value:.{places}f} {unit}"


def load(path: pathlib.Path) -> list[dict]:
    rows = []
    for line in path.open():
        line = line.strip()
        if line:
            try:
                rows.append(json.loads(line))
            except Exception:
                pass
    return rows


def by_track(rows: list[dict]) -> "OrderedDict[str, list[dict]]":
    groups: OrderedDict[str, list[dict]] = OrderedDict()
    for row in rows:
        if row.get("k") == "pos" and row.get("status") == "Playing":
            groups.setdefault(row.get("trackid") or "", []).append(row)
    return groups


def fit_residuals(samples: list[dict]) -> tuple[float, list[float]]:
    """Least-squares rate and the residuals against it, in ms."""
    t0, p0 = samples[0]["mono"], samples[0]["pos_ms"]
    xs = [s["mono"] - t0 for s in samples]
    ys = [s["pos_ms"] - p0 for s in samples]
    xm, ym = st.fmean(xs), st.fmean(ys)
    den = sum((x - xm) ** 2 for x in xs)
    rate = (sum((x - xm) * (y - ym) for x, y in zip(xs, ys)) / den) if den else 0.0
    return rate / 1000.0, [y - rate * x for x, y in zip(xs, ys)]


def nearest(series_t: list[float], series_v: list[float], when: float,
            window: float) -> "float | None":
    if not series_t:
        return None
    i = bisect.bisect_left(series_t, when)
    best = None
    for j in (i - 1, i):
        if 0 <= j < len(series_t) and abs(series_t[j] - when) <= window:
            if best is None or abs(series_t[j] - when) < abs(series_t[best] - when):
                best = j
    return None if best is None else series_v[best]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("run")
    ap.add_argument("--lock-history", default="")
    ap.add_argument("--json", default="")
    args = ap.parse_args(argv)

    rows = load(pathlib.Path(args.run))
    out: dict = {}

    # ── the player's own clock ──────────────────────────────────────────
    groups = by_track(rows)
    per_track = []
    for trackid, samples in groups.items():
        if len(samples) < 200:
            continue
        # Drop the first second (the jump at Play) and any sample pinned at
        # the song's own length (the blended-transition freeze), both of
        # which are real player behaviour and not clock noise.
        body = [s for s in samples[20:]
                if not (s.get("len_ms") and s["pos_ms"] >= s["len_ms"])]
        if len(body) < 200:
            continue
        rate, residuals = fit_residuals(body)
        per_track.append({
            "track": trackid.rsplit("/", 1)[-1],
            "samples": len(body),
            "seconds": round(body[-1]["mono"] - body[0]["mono"], 1),
            "rate": round(rate, 7),
            "residual_sd_ms": round(st.pstdev(residuals), 3),
            "residual_p2p_ms": round(max(residuals) - min(residuals), 2),
            "read_us_median": round(st.median([s["read_us"] for s in body]), 1),
        })
    out["player_clock"] = per_track
    reads = [s["read_us"] for s in rows if s.get("k") == "pos"]
    cadence = [b["mono"] - a["mono"] for a, b in
               zip([r for r in rows if r.get("k") == "pos"],
                   [r for r in rows if r.get("k") == "pos"][1:])
               if 0 < b["mono"] - a["mono"] < 1.0]
    out["player_clock_overall"] = {
        "samples": len(reads),
        "read_us_median": round(st.median(reads), 1) if reads else None,
        "read_us_p95": round(_quant(reads, 0.95), 1) if reads else None,
        "cadence_ms_median": round(1000 * st.median(cadence), 2) if cadence else None,
        "cadence_ms_p95": round(1000 * _quant(cadence, 0.95), 2) if cadence else None,
        "container_minus_host_ms_median": round(1000 * st.median(
            [r["host_mono"] - r["mono"] for r in rows
             if r.get("k") == "pos" and "host_mono" in r]), 3),
    }

    # ── the sink ────────────────────────────────────────────────────────
    sink = [r for r in rows if r.get("k") == "sink" and r.get("state") == "RUNNING"]
    sink_t = [s["mono"] for s in sink]
    sink_v = [s["actual_us"] / 1000.0 for s in sink]
    corr_rows = []
    for trackid, samples in groups.items():
        body = [s for s in samples[20:]
                if not (s.get("len_ms") and s["pos_ms"] >= s["len_ms"])]
        if len(body) < 400 or len(sink) < 20:
            continue
        _rate, residuals = fit_residuals(body)
        pairs = []
        for sample, residual in zip(body, residuals):
            value = nearest(sink_t, sink_v, sample["mono"], 0.6)
            if value is not None:
                pairs.append((value, residual))
        if len(pairs) < 50:
            continue
        xs = [p[0] for p in pairs]
        ys = [p[1] for p in pairs]
        sx, sy = st.pstdev(xs), st.pstdev(ys)
        cov = st.fmean([(x - st.fmean(xs)) * (y - st.fmean(ys)) for x, y in pairs])
        corr_rows.append({
            "track": trackid.rsplit("/", 1)[-1], "pairs": len(pairs),
            "sink_sd_ms": round(sx, 1), "residual_sd_ms": round(sy, 3),
            "correlation": round(cov / (sx * sy), 4) if sx and sy else None,
            "slope_ms_per_ms": round(cov / (sx * sx), 5) if sx else None,
        })
    out["sink"] = {
        "samples": len(sink),
        "min_ms": round(min(sink_v), 1) if sink_v else None,
        "median_ms": round(st.median(sink_v), 1) if sink_v else None,
        "max_ms": round(max(sink_v), 1) if sink_v else None,
        "sd_ms": round(st.pstdev(sink_v), 1) if len(sink_v) > 1 else None,
        "configured_ms": (sink[0]["configured_us"] / 1000.0 if sink else None),
        "vs_player_residual": corr_rows,
    }

    # ── the composed path delay ─────────────────────────────────────────
    river = [(r["host_mono"], float(r["v"]["effects_fire_later_by_ms"]))
             for r in rows if r.get("k") == "river" and isinstance(r.get("v"), dict)
             and "effects_fire_later_by_ms" in r["v"]]
    snap = [r["v"] for r in rows if r.get("k") == "snapcast" and isinstance(r.get("v"), dict)]
    buffer_ms = next((s["stream_buffer_ms"] for s in snap
                      if s.get("stream_buffer_ms") is not None), None)
    host_ms = next((s["effects_host_latency_ms"] for s in snap
                    if s.get("effects_host_latency_ms") is not None), None)
    fixed = (buffer_ms or 0) + (host_ms or 0)
    totals = [(t, v + fixed) for t, v in river]
    out["path_delay"] = {
        "snapserver_buffer_ms": buffer_ms,
        "effects_host_latency_ms": host_ms,
        "river_min_ms": min(v for _t, v in river) if river else None,
        "river_median_ms": round(st.median([v for _t, v in river]), 1) if river else None,
        "river_max_ms": max(v for _t, v in river) if river else None,
        "total_median_ms": round(st.median([v for _t, v in totals]), 1) if totals else None,
        "readings": len(river),
    }

    # ── the boundary ────────────────────────────────────────────────────
    flips = [(r["mono"], r.get("trackid") or "") for r in rows
             if r.get("k") == "pos" and r.get("boundary")]
    bridge_changes = []
    previous = object()
    for row in rows:
        if row.get("k") != "spectra" or not isinstance(row.get("v"), dict):
            continue
        track = ((row["v"].get("bridge") or {}).get("track") or {})
        uri = track.get("uri")
        if uri != previous:
            bridge_changes.append((row["host_mono"], uri or ""))
            previous = uri
    boundaries = []
    for when, trackid in flips:
        tail = trackid.rsplit("/", 1)[-1]
        later = [t for t, uri in bridge_changes if uri.endswith(tail) and t >= when - 1.0]
        if later:
            boundaries.append({"track": tail,
                               "player_ahead_s": round(later[0] - when, 3)})
    leads = [b["player_ahead_s"] for b in boundaries]
    out["boundary"] = {
        "transitions": len(boundaries),
        "rows": boundaries,
        "median_s": round(st.median(leads), 3) if leads else None,
        "min_s": round(min(leads), 3) if leads else None,
        "max_s": round(max(leads), 3) if leads else None,
    }

    # ── the source clock: what the Web API position costs today ─────────
    spectra_rows = [r for r in rows if r.get("k") == "spectra"
                    and isinstance(r.get("v"), dict)]
    pos_rows = [r for r in rows if r.get("k") == "pos"]
    pos_t = [r["host_mono"] for r in pos_rows]
    diffs_by_uri: dict = {}
    for row in spectra_rows:
        track = ((row["v"].get("bridge") or {}).get("track") or {})
        if not track.get("is_playing") or track.get("position_ms") is None:
            continue
        index = bisect.bisect_left(pos_t, row["host_mono"])
        candidate = None
        for j in (index - 1, index):
            if 0 <= j < len(pos_rows) and abs(pos_t[j] - row["host_mono"]) < 0.2:
                candidate = pos_rows[j]
                break
        if candidate is None or candidate.get("status") != "Playing":
            continue
        uri = track.get("uri") or ""
        if not uri.endswith((candidate.get("trackid") or "").rsplit("/", 1)[-1]):
            continue
        if candidate.get("len_ms") and candidate["pos_ms"] >= candidate["len_ms"]:
            continue
        diffs_by_uri.setdefault(uri, []).append(
            candidate["pos_ms"] - float(track["position_ms"]))
    source = []
    for uri, values in diffs_by_uri.items():
        if len(values) < 20:
            continue
        source.append({
            "track": uri.rsplit(":", 1)[-1], "samples": len(values),
            "mean_ms": round(st.fmean(values), 1),
            "sd_ms": round(st.pstdev(values), 1),
            "p2p_ms": round(max(values) - min(values), 1),
        })
    everything = [v for values in diffs_by_uri.values() for v in values]
    out["source_clock"] = {
        "per_track": source,
        "samples": len(everything),
        "mean_ms": round(st.fmean(everything), 1) if everything else None,
        "sd_ms": round(st.pstdev(everything), 1) if len(everything) > 1 else None,
        "p2p_ms": round(max(everything) - min(everything), 1) if everything else None,
    }

    # ── today's spread, for the comparison ──────────────────────────────
    if args.lock_history:
        body = json.loads(pathlib.Path(args.lock_history).read_text())
        entries = body.get("entries") or []
        per_uri: dict = {}
        for entry in entries:
            if entry.get("offset_ms") is not None:
                per_uri.setdefault(entry["uri"], []).append(entry["offset_ms"])
        spreads = sorted(max(v) - min(v) for v in per_uri.values() if len(v) >= 2)
        locked = [e for e in entries if e.get("locked")]
        ttl = sorted(e["time_to_lock_ms"] for e in entries
                     if e.get("time_to_lock_ms") is not None)
        out["today"] = {
            "plays": len(entries),
            "lock_rate_pct": round(100 * len(locked) / len(entries), 1) if entries else None,
            "time_to_lock_median_ms": st.median(ttl) if ttl else None,
            "time_to_lock_p90_ms": _quant(ttl, 0.9),
            "songs_with_repeats": len(spreads),
            "same_song_spread_median_ms": st.median(spreads) if spreads else None,
            "same_song_spread_p90_ms": _quant(spreads, 0.9),
        }

    print(json.dumps(out, indent=2))
    if args.json:
        pathlib.Path(args.json).write_text(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
