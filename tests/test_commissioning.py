"""THE COMMISSIONING RUN AND THE FROZEN TABLE.

Two things are proven here, and the second is the one that makes the first
worth anything:

  1. a SYNTHETIC room whose arrangement is known before the run — the whole
     chain, from the stored composition through the real `CommissionProgram`
     and the real pattern strings to the decode and the judged table —
     comes out green; and
  2. a DELIBERATELY CORRUPTED stack fails THE RIGHT ROW, with the
     attribution the plan's own table names, including the two
     his-data-is-wrong outcomes that must be reported as FINDINGS and never
     as commissioning failures.

The fake camera renders from the writes the REAL program produced, so the
lamp's wire format, the composition's index mapping and the decoder are
exercised against each other rather than against a convenient stub. No
network, no lights, no phone, no store outside a tmp path.
"""
from __future__ import annotations

import asyncio
import json
import math

import numpy as np
import pytest

from spectra.services import capture_settings
from spectra.services import commission_compare as cc
from spectra.services import commissioning, gray_code, mapping_session

W, H = 320, 180


# ── his real tv-mapper's shape, as stored (read from the live config) ──────
# tv-mapper: mapping "copy", five segments across three fixtures
#   tv-backlight 0-559, sconce-right 0-27, sconce-right 28-87,
#   sconce-left 0-27, sconce-left 28-87                       = 736 pixels
def _virtual(vid, segments, mapping="span", rows=1, grouping=1):
    pixels = sum(hi - lo + 1 for _d, lo, hi in segments)
    return {"id": vid, "active": True,
            "segments": [[d, lo, hi, False, 0] for d, lo, hi in segments],
            "pixel_count": pixels,
            "config": {"mapping": mapping, "rows": rows, "grouping": grouping},
            "effect": {"type": "singleColor", "config": {}}}


def _idle(virtual):
    virtual["active"] = False
    return virtual


def _his_room(tv=60, sconce=8):
    """His composition in miniature — the same SHAPE (copy mapper, five
    segments, three fixtures, two of them split in two) at a size a test
    can render. The proportions are what the code sees; the pixel counts
    only decide how long a real run takes."""
    half = sconce // 2
    return {
        "tv-mapper": _virtual("tv-mapper", [
            ("tv-backlight", 0, tv - 1),
            ("sconce-kitchen-right", 0, half - 1),
            ("sconce-kitchen-right", half, sconce - 1),
            ("sconce-kitchen-left", 0, half - 1),
            ("sconce-kitchen-left", half, sconce - 1)], mapping="copy"),
        # IDLE, exactly as his real config has them: the copy carrier
        # stands in front of them, so the run has to bring each one up for
        # the capture and put it back.
        "tv-backlight": _idle(_virtual("tv-backlight",
                                       [("tv-backlight", 0, tv - 1)])),
        "sconce-kitchen-left": _idle(_virtual(
            "sconce-kitchen-left", [("sconce-kitchen-left", 0, sconce - 1)])),
        "sconce-kitchen-right": _idle(_virtual(
            "sconce-kitchen-right", [("sconce-kitchen-right", 0, sconce - 1)])),
    }


def _truth_layout(total: int, tv: int, sconce: int):
    """WHERE those pixels actually are, in the fake camera's frame: the TV
    as a wrapped ring, each sconce as a short vertical line to one side —
    his room's shape, and the answer the run must recover."""
    layout = {}
    per = tv // 4
    for i in range(tv):
        side, k = i // per, (i % per) / per
        if side == 0:
            layout[i] = (0.30 + 0.40 * k, 0.25)
        elif side == 1:
            layout[i] = (0.70, 0.25 + 0.35 * k)
        elif side == 2:
            layout[i] = (0.70 - 0.40 * k, 0.60)
        else:
            layout[i] = (0.30, 0.60 - 0.35 * k)
    for j in range(sconce):
        layout[tv + j] = (0.86, 0.30 + 0.30 * j / max(1, sconce - 1))
    for j in range(sconce):
        layout[tv + sconce + j] = (0.14, 0.30 + 0.30 * j / max(1, sconce - 1))
    assert len(layout) == total
    return layout


# ── the fakes ──────────────────────────────────────────────────────────────

class _TimedGrid:
    """One arrived frame as the GRIDS ring holds it: a timestamp and
    something `stream_lag.grid_mean` can reduce. The real ring holds the
    64x36 downsample of every frame that arrives; a 1x1 array of that
    frame's own mean is the same scalar by a shorter road, and the mean is
    all `capture_settings.stream_lag_crossing` ever reads."""

    __slots__ = ("at_s", "grid")

    def __init__(self, at_s: float, value: float):
        self.at_s = at_s
        self.grid = np.full((1, 1), float(value))


class _GridRing:
    """The GRIDS RING, as the live session holds it: a MUTATING object, not
    a list that was copied once. `stream_lag.measure` reads
    `session.grids` once and then re-`list()`s it as the clock moves — a
    snapshot taken at the top would answer every poll with the frames that
    had arrived before the room was ever written to, which is a fake that
    passes a broken run."""

    def __init__(self, clock, fps, grid_mean):
        self._clock, self._fps, self._mean = clock, fps, grid_mean

    def __iter__(self):
        """Every frame that has ARRIVED by now, newest last and bounded the
        way the real ring is (`mapping_session.GRID_RING`) — generated on
        read, because in this harness a frame exists exactly when the clock
        has passed its arrival time."""
        count = int(self._clock() * self._fps) + 1
        first = max(0, count - mapping_session.GRID_RING)
        for k in range(first, count):
            at = k / self._fps
            yield _TimedGrid(at, self._mean(at))

    def __len__(self):
        return len(list(iter(self)))


class FakeSession(capture_settings.SessionCameraDouble):
    """A phone that is connected, locked, and renders whatever the run last
    wrote — including WHEN each fixture's light arrives, so the latency row
    is measuring something real rather than a stub. `render(at_s)` is
    supplied by the harness so a test can corrupt the room, delay one
    fixture, or show the whole room LATE, without touching the run."""

    def __init__(self, render, clock, *, fps=30.0, grid_mean=None):
        self.pose_id = "pose-test"
        self.run_abort = None
        self.keep_full_frames = False
        self.full = []
        self._render = render
        self._clock = clock
        self._fps = fps
        #: WHAT THE GRIDS RING ANSWERS WITH, or None for a double that has
        #: no such ring at all. Left None by default on purpose: every
        #: test written before the stream-lag measurement existed must stay
        #: byte-identical, which is exactly what "this session cannot say"
        #: buys (`stream_lag.measure`'s `supported=False`).
        self.grids = (None if grid_mean is None
                      else _GridRing(clock, fps, grid_mean))
        self.lock = type("L", (), {"exposure_locked": True,
                                   "white_balance_locked": True,
                                   "exposure_mode": "manual",
                                   "white_balance_mode": "manual"})()

    def refusal(self):
        return None

    async def gather_full(self, seconds, *, min_frames=1):
        n = max(min_frames, int(seconds * self._fps))
        start = self._clock()
        self._advance(seconds)
        out = []
        for k in range(n):
            at = start + k / self._fps
            out.append(type("TF", (), {
                "at_s": at,
                "frame": self._render(at).astype(np.uint8)})())
        return out

    #: the harness's clock, moved on by however long a gather covered
    _advance = staticmethod(lambda seconds: None)


class FakeCtx:
    def __init__(self, sink):
        self._sink = sink

    async def apply_scene(self, writes=None, transition_ms=None):
        self._sink(list(writes or []))


class Harness:
    """The room: it holds the live virtuals, runs the REAL program's writes
    through a fake camera, and records what the run did to it."""

    def __init__(self, *, tv=60, sconce=8, dead=None, corrupt=None,
                 layout=None, fps=30.0, device_delay_ms=None,
                 radius_px=2.0, stream_lag_s=None, noise=0.0, noise_seed=0,
                 abort_at=None, abort_reason="the room was handed back"):
        self.virtuals = _his_room(tv, sconce)
        self.total = tv + 2 * sconce
        self.layout = layout or _truth_layout(self.total, tv, sconce)
        self.dead = set(dead or ())
        #: how big a camera pixel each composition pixel is worth. The field
        #: regime's whole problem is that this is far too small to tell them
        #: apart — see `test_a_composition_the_camera_cannot_resolve...`.
        self.radius_px = radius_px
        self.corrupt = corrupt          # callable(lit set) -> lit set
        self.writes: list[dict] = []
        self.closed = 0
        #: the steps opened in the CURRENT hold session, cleared on close
        self.holds: list[str] = []
        #: the `max_duration_s` each hold session was opened with
        self.ceilings: list = []
        self.activated: list[str] = []
        self.deactivated: list[str] = []
        self.t = 0.0
        #: how long after a write each fixture's light actually appears —
        #: the thing row 5 measures. Zero for all of them by default.
        self.device_delay_ms = dict(device_delay_ms or {})
        #: HOW LATE THE DELIVERED STREAM IS — the whole room, not one
        #: fixture. `device_delay_ms` above models a FIXTURE whose light
        #: appears late; this models a CAMERA whose pictures are of the
        #: room as it was this long ago, which is the kiosk Brio's own
        #: measured 1.1-1.5s (`docs/CAPTURE_CLIENT_HOST.md`). Both
        #: directions matter: a lagging stream shows the previous LIT
        #: pattern after a dark write just as it shows the dark room after
        #: a lit one, which a per-fixture arrival delay cannot express.
        #: None (the default) is no ring and no lag at all, so every test
        #: written before this existed is byte-identical.
        self.stream_lag_s = stream_lag_s
        #: A REAL CAMERA'S OWN WOBBLE, on each frame's mean — the grey
        #: levels a sensor reports differently for an unchanged scene. It
        #: is tiny on purpose: the defect of 2026-12-26 is that a 0.001
        #: level was enough to pass for the light arriving, because the
        #: crossing was read while the only post-write samples were still
        #: of the dark room. Zero (the default) is the noise-free camera
        #: every other test in this file uses.
        self.noise = float(noise)
        self._noise_rng = np.random.default_rng(noise_seed)
        #: WHEN THE RUN IS STOPPED, in the harness's own clock — `abort_at`
        #: seconds in, the session starts reporting `run_abort`, exactly as
        #: `night_run.abort()` does to a live one.
        self.abort_at = abort_at
        self.abort_reason = abort_reason
        #: EVERY write, with when it landed — a lagging camera is showing
        #: one of the EARLIER ones, so "the last write" is not enough.
        self.write_log: list[tuple[float, list[dict]]] = []
        self._blobs: dict = {}
        self._frame_cache: dict = {}
        self._mean_cache: dict = {}
        self._write_seq = 0
        self.session = FakeSession(
            self.render, lambda: self.t, fps=fps,
            grid_mean=(None if stream_lag_s is None else self.frame_mean))
        self.session._advance = self._advance_clock
        self.composition = None

    # the lamp -> the camera
    def _lit_indices(self, writes=None) -> set[int]:
        lit: set[int] = set()
        for write in (self.writes if writes is None else writes):
            if write.get("effect_type") != commissioning.PATTERN_EFFECT_TYPE:
                continue
            pattern = (write.get("config") or {}).get("pattern") or ""
            arr = self.composition.pixel_map.get(write["virtual_id"])
            if arr is None:
                continue
            for pixel, char in enumerate(pattern):
                if char == "1" and pixel < len(arr) and arr[pixel] >= 0:
                    lit.add(int(arr[pixel]))
        if self.corrupt is not None:
            lit = self.corrupt(lit)
        return lit

    def _device_of(self, index: int) -> str:
        for seg in self.composition.segments:
            if seg.start <= index <= seg.end:
                return seg.device_id
        return ""

    def _shown_at(self, at_s: float) -> tuple[int, float]:
        """WHICH WRITE a frame stamped `at_s` is a picture of, and how long
        after that write the pictured moment was — the two numbers a
        lagging stream makes different from "the last write, just now".

        Returns (index into `write_log`, elapsed seconds), or (-1, 0.0) for
        a frame of a room nothing had been written to yet."""
        shown = float(at_s) - float(self.stream_lag_s or 0.0)
        for i in range(len(self.write_log) - 1, -1, -1):
            at, _writes = self.write_log[i]
            if at <= shown:
                return i, shown - at
        return -1, 0.0

    def render(self, at_s: float = 1e9) -> np.ndarray:
        """The room as the camera's frame STAMPED `at_s` shows it: the write
        that was in effect at the pictured moment, with any fixture whose
        own light had not arrived by then still dark.

        Cached per (write, set of arrived fixtures) so a fast camera in a
        test renders three distinct pictures rather than three hundred
        identical ones."""
        index, elapsed = self._shown_at(at_s)
        elapsed_ms = elapsed * 1000.0
        arrived = tuple(sorted(d for d, ms in
                               [(d, self.device_delay_ms.get(d, 0.0))
                                for d in self.composition.devices]
                               if ms <= elapsed_ms))
        key = (index, arrived)
        got = self._frame_cache.get(key)
        if got is None:
            writes = self.write_log[index][1] if index >= 0 else []
            lit = {i for i in self._lit_indices(writes)
                   if self._device_of(i) in arrived}
            got = gray_code.render_frame(
                self.layout, lit, width=W, height=H,
                radius_px=self.radius_px, dead=self.dead, blobs=self._blobs)
            self._frame_cache[key] = got
        return got

    def frame_mean(self, at_s: float) -> float:
        """What the GRIDS ring holds for the frame stamped `at_s` — one
        scalar, cached per distinct picture so the stream-lag poll loop
        costs arithmetic rather than a render per sample."""
        index, elapsed = self._shown_at(at_s)
        arrived = tuple(sorted(d for d, ms in
                               [(d, self.device_delay_ms.get(d, 0.0))
                                for d in self.composition.devices]
                               if ms <= elapsed * 1000.0))
        key = (index, arrived)
        got = self._mean_cache.get(key)
        if got is None:
            got = float(self.render(at_s).mean())
            self._mean_cache[key] = got
        if not self.noise:
            return got
        # PER FRAME, never per cached picture: the wobble is the camera
        # reporting one unchanged scene differently each time it is read,
        # which is the whole of what fooled the crossing.
        return got + float(self._noise_rng.normal(0.0, self.noise))

    # the deps
    def deps(self):
        from spectra.services import room_mapping

        async def get_virtuals():
            return self.virtuals

        async def open_hold(program, intensity, *, step, heartbeat_timeout_s,
                            max_duration_s=None):
            if not self.holds:
                # The hold's own ceiling is read on the FIRST open of a
                # session only (`flare_preview_hold.open_program_hold`), so
                # that is the one this harness records.
                self.ceilings.append(max_duration_s)
            self.holds.append(step)
            await program.execute(step, FakeCtx(self._take))
            return {"held": True, "step": step}

        async def close_hold():
            self.closed += 1
            self.holds = []
            return {"reverted": True}

        async def sleep(seconds):
            self.t += float(seconds)
            if self.abort_at is not None and self.t >= self.abort_at:
                self.session.run_abort = self.abort_reason

        async def activate(vid):
            self.activated.append(vid)
            self.virtuals[vid]["active"] = True

        async def deactivate(vid):
            self.deactivated.append(vid)
            self.virtuals[vid]["active"] = False

        async def fixture_devices():
            return []

        async def carrier_devices():
            return {"tv-mapper": [{"id": d, "type": "wled"} for d in
                                  ("tv-backlight", "sconce-kitchen-left",
                                   "sconce-kitchen-right")]}

        return room_mapping.RunDeps(
            session=self.session, get_virtuals=get_virtuals,
            open_hold=open_hold, close_hold=close_hold, sleep=sleep,
            clock=lambda: self.t, carrier_devices=carrier_devices,
            spectra_owns=lambda: True, activate=activate,
            deactivate=deactivate, fixture_devices=fixture_devices)

    def _advance_clock(self, seconds: float) -> None:
        self.t += float(seconds)

    def _take(self, writes):
        self.writes = writes
        self._write_seq += 1
        self.t += 0.01
        self.write_log.append((self.t, list(writes)))

    def run(self, **kw):
        comp = commissioning.resolve_composition(
            "tv-mapper", self.virtuals,
            [{"id": d, "type": "wled"} for d in
             ("tv-backlight", "sconce-kitchen-left", "sconce-kitchen-right")])
        self.composition = comp
        return asyncio.run(commissioning.run_commission(
            "tv-mapper", self.deps(), **kw))


def _rows(result):
    return {r["field"]: r for r in result.table["rows"]}


# ── the composition ────────────────────────────────────────────────────────

def test_composition_is_the_stored_mappers_own_five_segments():
    virtuals = _his_room(tv=560, sconce=88)
    comp = commissioning.resolve_composition("tv-mapper", virtuals, [])
    assert comp.total == 736                      # 560 + 28 + 60 + 28 + 60
    assert [(s.device_id, s.start, s.end) for s in comp.segments] == [
        ("tv-backlight", 0, 559),
        ("sconce-kitchen-right", 560, 603),
        ("sconce-kitchen-right", 604, 647),
        ("sconce-kitchen-left", 648, 691),
        ("sconce-kitchen-left", 692, 735)]
    # driven through the fixtures' own strips, never the copy carrier
    assert comp.virtual_ids == ["sconce-kitchen-left", "sconce-kitchen-right",
                                "tv-backlight"]
    assert comp.mapper_id not in comp.pixel_map
    # and every composition index is addressed exactly once
    used = np.concatenate([a[a >= 0] for a in comp.pixel_map.values()])
    assert sorted(used.tolist()) == list(range(736))
    assert gray_code.bits_needed(comp.total) == 10


def test_a_fixture_with_no_addressable_virtual_is_refused_by_name():
    virtuals = _his_room()
    del virtuals["sconce-kitchen-left"]
    with pytest.raises(commissioning.CompositionRefused) as exc:
        commissioning.resolve_composition("tv-mapper", virtuals, [])
    assert "sconce-kitchen-left" in str(exc.value)
    assert "cannot be commissioned as stored" in str(exc.value)


def test_grouped_pixels_are_refused_rather_than_averaged():
    virtuals = _his_room()
    virtuals["tv-backlight"]["config"]["grouping"] = 2
    with pytest.raises(commissioning.CompositionRefused) as exc:
        commissioning.resolve_composition("tv-mapper", virtuals, [])
    assert "groups 2 pixels" in str(exc.value)


def test_a_copy_mapper_with_no_stored_layout_says_so_rather_than_inventing_one():
    virtuals = _his_room()
    layout, note = commissioning.stored_layout(
        "tv-mapper", virtuals["tv-mapper"], 76, None)
    assert layout is None
    assert "stores a pixel ORDER but no 2-D layout" in note
    assert "device profile" in note


# ── the whole run, against a known arrangement ─────────────────────────────

def test_a_known_arrangement_comes_back_and_the_frozen_table_is_green(tmp_path):
    h = Harness()
    result = h.run(layout=h.layout, instrument={})
    assert result.ok, result.reason
    rows = _rows(result)
    assert rows["Pixel count seen"]["verdict"] == cc.PASS
    assert rows["Pixel ordering"]["verdict"] == cc.PASS
    assert rows["2-D arrangement"]["verdict"] == cc.PASS
    assert rows["Cross-device stitch"]["verdict"] == cc.PASS
    # the latency row has no second instrument to compare against here, so
    # it is UNMEASURED and the verdict is therefore incomplete — never a
    # silent pass
    assert rows["Device latency"]["verdict"] == cc.UNMEASURED
    assert result.table["verdict"] == "incomplete"
    # ~23 captures: dark + full + 2 per bit + the CLOSING dark the ambient
    # gate ends every stack on (spectra/services/ambient_stability.py)
    bits = gray_code.bits_needed(h.total)
    assert len(result.captures) == 3 + 2 * bits
    assert [c["label"] for c in result.captures][-1] == "run1/dark-end"


def test_the_run_restores_in_a_finally_even_though_it_succeeded():
    h = Harness()
    result = h.run(layout=h.layout, instrument={})
    assert result.ok
    # ONE continuous hold per pass, released by the run itself
    assert h.closed == 1
    # the idle substitutes were brought up and put back
    assert set(h.activated) == set(h.deactivated) == {
        "sconce-kitchen-left", "sconce-kitchen-right", "tv-backlight"}
    # the full-resolution ring is off again
    assert h.session.keep_full_frames is False


def test_running_it_twice_bounds_the_instruments_own_noise():
    h = Harness()
    result = h.run(repeat=2, layout=h.layout, instrument={})
    assert result.ok and result.repeats == 2
    assert h.closed == 2                       # one hold per pass
    assert result.agreement["compared"] >= int(0.9 * h.total)
    assert result.agreement["median_shift"] < 0.01


# ── the corrupted stacks: each fails ITS OWN row ───────────────────────────

def test_dead_pixels_are_a_finding_about_his_hardware_not_a_failure():
    h = Harness(dead={20, 21, 44})
    result = h.run(layout=h.layout, instrument={})
    row = _rows(result)["Pixel count seen"]
    assert row["verdict"] == cc.FINDING
    assert "dead pixels" in row["indicts"]
    assert result.table["verdict"] == "incomplete"   # never "fail"
    assert any("dead pixels" in f["indicts"] for f in result.table["findings"])


def test_a_whole_occluded_stretch_indicts_the_commissioning_run():
    # a third of the TV hidden behind something: broad, not dead LEDs
    h = Harness(dead=set(range(10, 34)))
    result = h.run(layout=h.layout, instrument={})
    row = _rows(result)["Pixel count seen"]
    assert row["verdict"] == cc.FAIL
    assert "occlusion or blob-merge" in row["indicts"]
    assert result.table["verdict"] == "fail"


def test_a_scrambled_order_indicts_the_sequencing():
    """The pixels are all seen, in the right places — but the composition
    order they are addressed in is shuffled inside one segment. That is the
    table's "scrambled order" row and nothing else."""
    truth = _truth_layout(76, 60, 8)
    shuffled = dict(truth)
    block = list(range(12, 40))
    rolled = block[::-1][:7] + block[7:]
    for a, b in zip(block, rolled):
        shuffled[a] = truth[b]
    h = Harness(layout=shuffled)
    result = h.run(layout=None, instrument={})
    rows = _rows(result)
    assert rows["Pixel ordering"]["verdict"] == cc.FAIL
    assert "sequencing defect" in rows["Pixel ordering"]["indicts"]
    assert result.table["verdict"] == "fail"


def test_one_stretch_off_the_stored_layout_is_a_finding_about_his_mapper():
    """The plan's "the hand-built mapper has been slightly wrong all along"
    outcome, and the shape it really takes: the room is exactly as it always
    was, and the STORED layout has the television at the wrong angle
    relative to the sconces. Most of the composition still agrees with one
    fit; one authored stretch does not.

    Reported as a FINDING — "arguably the most valuable outcome available",
    in the plan's own words — and never as a commissioning failure."""
    h = Harness()
    stored = dict(h.layout)
    tv = [i for i in range(h.total) if i < 60]
    cx = float(np.mean([h.layout[i][0] for i in tv]))
    cy = float(np.mean([h.layout[i][1] for i in tv]))
    turn = math.radians(35)
    for i in tv:
        x, y = h.layout[i]
        dx, dy = x - cx, y - cy
        stored[i] = (cx + dx * math.cos(turn) - dy * math.sin(turn),
                     cy + dx * math.sin(turn) + dy * math.cos(turn))
    result = h.run(layout=stored, instrument={})
    row = _rows(result)["2-D arrangement"]
    assert row["verdict"] == cc.FINDING, row
    assert "hand-built mapper" in row["indicts"]
    assert result.table["verdict"] in ("findings", "incomplete")
    assert "fail" != result.table["verdict"]


def test_a_layout_nothing_agrees_with_indicts_the_camera_geometry():
    """The other side of the same row: every pixel of the stored layout
    nudged a different way. No single fit reconciles most of it, which is
    not what one wrong authored stretch looks like — so the failure indicts
    this instrument, per the table."""
    rng = np.random.default_rng(5)
    h = Harness()
    stored = {i: (min(0.99, max(0.01, x + rng.normal(0, 0.05))),
                  min(0.99, max(0.01, y + rng.normal(0, 0.05))))
              for i, (x, y) in h.layout.items()}
    result = h.run(layout=stored, instrument={})
    row = _rows(result)["2-D arrangement"]
    assert row["verdict"] == cc.FAIL
    assert "camera-geometry defect" in row["indicts"]
    assert result.table["verdict"] == "fail"


def test_a_stale_stitched_sconce_is_a_finding_about_the_stored_mapper():
    """Row 4's own his-data outcome: a sconce that is the right SHAPE in the
    wrong PLACE — a stale stored offset, not a capture that misaligned."""
    h = Harness()
    stored = dict(h.layout)
    for i in range(60, 68):                 # the whole right sconce, shifted
        x, y = stored[i]
        stored[i] = (min(0.99, x + 0.12), y)
    result = h.run(layout=stored, instrument={})
    row = _rows(result)["Cross-device stitch"]
    assert row["verdict"] == cc.FINDING
    assert "stale stitched segment" in row["indicts"]


def test_latency_disagreement_indicts_an_instrument_and_a_slow_camera_is_unmeasured():
    fast = cc.row_latency({"a": 10.0, "b": 40.0}, {"a": 0.0, "b": 5.0},
                          resolution_ms=8.0)
    assert fast.verdict == cc.FAIL
    assert "one of the two instruments" in fast.indicts

    agree = cc.row_latency({"a": 10.0, "b": 40.0}, {"a": 0.0, "b": 25.0},
                           resolution_ms=8.0)
    assert agree.verdict == cc.PASS

    slow = cc.row_latency({"a": 10.0, "b": 40.0}, {"a": 0.0, "b": 5.0},
                          resolution_ms=200.0)
    assert slow.verdict == cc.UNMEASURED
    assert "cannot resolve 15 ms" in slow.indicts


def test_the_run_measures_a_real_per_device_arrival_when_the_camera_is_fast():
    """The commissioning side of row 5 is a real measurement, not a stub:
    the fake camera's frames carry times, one fixture's light is made to
    arrive genuinely late, and the run recovers that delay from the
    dark -> full step."""
    h = Harness(fps=100.0, device_delay_ms={"sconce-kitchen-right": 40.0})
    result = h.run(layout=h.layout, instrument={})
    assert result.ok
    numbers = _rows(result)["Device latency"]["numbers"]
    assert numbers["resolution_ms"] == pytest.approx(10.0, abs=1.0)
    got = numbers["commissioning_ms"]
    assert set(got) == {"sconce-kitchen-left", "sconce-kitchen-right",
                        "tv-backlight"}
    # the injected 40 ms comes back, within the camera's own 5 ms cadence
    assert got["sconce-kitchen-right"] - got["tv-backlight"] == \
        pytest.approx(40.0, abs=8.0)


def test_the_two_instruments_are_compared_as_differences_and_can_disagree():
    """Row 5 end to end on the run itself: an instrument that AGREES with
    the measured delay passes; one that does not is a FAIL that indicts an
    instrument rather than the fixture."""
    delay = {"sconce-kitchen-right": 40.0}
    agreeing = Harness(fps=100.0, device_delay_ms=delay).run(
        layout=None,
        instrument={"tv-backlight": 0.0, "sconce-kitchen-right": 40.0,
                    "sconce-kitchen-left": 0.0})
    row = _rows(agreeing)["Device latency"]
    assert row["verdict"] == cc.PASS, row

    disagreeing = Harness(fps=100.0, device_delay_ms=delay).run(
        layout=None,
        instrument={"tv-backlight": 0.0, "sconce-kitchen-right": 0.0,
                    "sconce-kitchen-left": 0.0})
    row = _rows(disagreeing)["Device latency"]
    assert row["verdict"] == cc.FAIL
    assert "one of the two instruments" in row["indicts"]


# ── refusals, before anything is written ──────────────────────────────────

def test_an_unlocked_camera_refuses_before_a_light_is_touched():
    h = Harness()
    h.session.refusal = lambda: "this browser will not lock EXPOSURE"
    result = h.run(layout=h.layout, instrument={})
    assert not result.ok and result.refusal == "camera_lock"
    assert h.writes == [] and h.closed == 0


def test_spectra_not_owning_the_lights_refuses_by_name():
    from spectra.services import room_mapping
    h = Harness()
    h.composition = commissioning.resolve_composition("tv-mapper", h.virtuals, [])
    deps = h.deps()
    deps = room_mapping.RunDeps(**{**deps.__dict__, "spectra_owns": lambda: False})
    result = asyncio.run(commissioning.run_commission("tv-mapper", deps))
    assert not result.ok and result.refusal == "ownership"
    assert "pattern lamp is an effect inside this process" in result.reason
    assert h.writes == []


# ── the store ──────────────────────────────────────────────────────────────

def test_results_are_stored_bounded_and_a_refusal_is_stored_too(tmp_path):
    path = tmp_path / "commissioning.json"
    h = Harness()
    body = commissioning.save_result(h.run(layout=h.layout, instrument={}),
                                     path=path)
    assert body["verdict"] == "incomplete"
    refused = commissioning.RunResult(mapper_id="tv-mapper", ok=False,
                                      reason="camera not locked",
                                      refusal="camera_lock")
    commissioning.save_result(refused, path=path)
    rows = commissioning.load_results(path)
    assert len(rows) == 2 and rows[-1]["refusal"] == "camera_lock"
    json.loads(path.read_text())            # genuinely serialisable
    for _ in range(commissioning.MAX_STORED_RESULTS + 3):
        commissioning.save_result(refused, path=path)
    assert len(commissioning.load_results(path)) == \
        commissioning.MAX_STORED_RESULTS


# ── THE FIELD REGIME (2026-09-01) ─────────────────────────────────────────
#
# Both of his real runs held the room dark for ~42 s, decoded 0 of 736, and
# handed the frozen table a "0 of 736" it could only attribute to occlusion
# or blob-merge — pointing at his room for a camera that, from where it was
# standing, images the whole composition into a few dozen pixels. The run
# now asks that question from the reference pair alone.

def _one_glow(total: int, span_px: float = 6.0):
    """Every composition pixel inside one small glow — his pose, where the
    whole thing arrives as three of these."""
    return {i: ((160.0 + (i / max(1, total - 1) - 0.5) * span_px) / W,
                90.0 / H) for i in range(total)}


def test_a_composition_the_camera_cannot_resolve_is_refused_by_name():
    h = Harness(layout=_one_glow(76), radius_px=1.0)
    result = h.run(layout=h.layout, instrument={})
    assert not result.ok
    assert result.refusal == "resolution"
    # the sentence names the measurement, the bar and what to do
    assert "cannot tell the composition's pixels apart" in result.reason
    assert result.resolution["verdict"] == gray_code.RESOLUTION_IMPOSSIBLE
    assert "camera pixels" in result.reason and "closer" in result.reason
    # TWO captures, not twenty-two: the dark and full references answer it
    assert len(result.captures) == 2
    assert [c["label"] for c in result.captures] == ["run1/dark", "run1/full"]
    # nothing judged, nothing claimed
    assert result.table == {} and result.decodes == []
    assert result.verdict == "refused"
    # and the measurement itself travels with the refusal
    assert 0 < result.resolution["camera_px_per_index"] < 2.0
    assert result.resolution["needed_camera_px"] == 152


def test_the_room_is_put_back_after_an_unresolvable_refusal():
    h = Harness(layout=_one_glow(76), radius_px=1.0)
    h.run(layout=h.layout, instrument={})
    assert h.closed == 1
    assert set(h.activated) == set(h.deactivated) == {
        "sconce-kitchen-left", "sconce-kitchen-right", "tv-backlight"}
    assert h.session.keep_full_frames is False


def test_a_resolvable_run_carries_the_same_measurement(tmp_path):
    """The number is worth as much on a green run — it says how much margin
    the pose had — so it is reported, not only refused on."""
    h = Harness()
    result = h.run(layout=h.layout, instrument={})
    assert result.ok
    assert result.resolution["resolvable"] is True
    assert result.resolution["camera_px_per_index"] >= 2.0
    assert result.decodes[0]["resolution"]["total"] == h.total
    # and every bit's own contrast, so a future failure says where it died
    contrast = result.decodes[0]["bit_contrast"]
    assert len(contrast) == gray_code.bits_needed(h.total)
    assert all(c["median_strength"] > gray_code.BIT_CONFIDENCE
               for c in contrast)


# ── A CAMERA THAT SHOWS THE ROOM LATE (HOUS-372-8, 2026-12-25) ────────────
#
# House's review of the rehearsal that measured nothing: `_capture` waited a
# FIXED 0.6s before every picture while this camera's delivered stream was
# often 1.1-1.5s behind the room, so a reading could "complete" and store a
# wrong result — Sep 24's two sconce results stored verdict FAIL for exactly
# that reason (19 of 88 and 10 of 88 pixels seen, and their "full" pictures
# multiply out to one lit frame in four).
#
# The room below is 16 pixels so a test can render it; the DEFECT does not
# care about the count, because the thing that breaks is the settle against
# the lag, and both are seconds. Every one of these lags must read 16 of 16.

_LAGGY = (0.0, 0.3, 1.15, 1.339, 1.533)


def _sixteen(**kw):
    """A 16-pixel copy of his composition — the same five segments across
    the same three fixtures, four pixels a sconce."""
    return Harness(tv=8, sconce=4, **kw)


@pytest.mark.parametrize("lag", _LAGGY)
def test_a_lagging_camera_still_reads_every_pixel(lag):
    h = _sixteen(stream_lag_s=lag)
    result = h.run(layout=h.layout, instrument={})
    assert result.ok, result.reason
    numbers = _rows(result)["Pixel count seen"]["numbers"]
    assert (numbers["seen"], numbers["total"]) == (16, 16), (
        f"a camera {lag}s behind the room read "
        f"{numbers['seen']} of {numbers['total']}")
    assert _rows(result)["Pixel count seen"]["verdict"] == cc.PASS
    assert _rows(result)["Pixel ordering"]["verdict"] == cc.PASS
    assert result.table["verdict"] != "fail"


@pytest.mark.parametrize("lag", _LAGGY)
def test_the_measured_lag_is_on_the_record_and_widened_the_settles(lag):
    """The number itself travels, like every other measurement this run
    takes: what the stream's lag was, what settle it bought, and the bound
    it was judged against."""
    h = _sixteen(stream_lag_s=lag)
    result = h.run(layout=h.layout, instrument={})
    assert result.ok, result.reason
    assert result.stream_lag["measured"] is True
    assert result.stream_lag["lag_s"] == pytest.approx(lag, abs=0.15)
    assert result.stream_lag["bound_s"] == capture_settings.STREAM_LAG_REFUSAL_S
    assert result.stream_lag["settle_s"] == pytest.approx(
        capture_settings.widen_settle(commissioning.SETTLE_S,
                                      result.stream_lag["lag_s"]), abs=1e-3)
    widened = result.stream_lag["settle_s"] > commissioning.SETTLE_S
    assert widened == (capture_settings.STREAM_LAG_SETTLE_MARGIN * lag
                       > commissioning.SETTLE_S)
    assert any("behind the room" in n for n in result.notes) == widened


def test_the_lag_is_measured_before_the_first_reference_capture():
    """ORDER IS THE WHOLE FIX. The dark and full references are the two
    captures the resolution report and the ambient track are opened on, so
    a lag learned AFTER them would already have corrupted the pair every
    later capture is differenced against."""
    h = _sixteen(stream_lag_s=1.339)
    result = h.run(layout=h.layout, instrument={})
    assert result.ok, result.reason
    assert [c["label"] for c in result.captures][:2] == ["run1/dark",
                                                         "run1/full"]
    # and every capture of the stack paid the widened settle, the first
    # reference included
    settle = result.stream_lag["settle_s"]
    assert settle > commissioning.SETTLE_S
    assert all(c["settle_s"] == pytest.approx(settle, abs=1e-3)
               for c in result.captures)


def test_the_probe_shares_the_passs_own_hold_and_its_ceiling():
    """The measurement is part of the pass's ONE continuous hold, not a
    second one: releasing the room between measuring the lag and using it
    would let the show's own light back in, and the lag would then describe
    a room the stack was not read in."""
    h = _sixteen(stream_lag_s=1.15)
    result = h.run(layout=h.layout, instrument={})
    assert result.ok, result.reason
    assert h.closed == 1
    # the hold was opened with a ceiling of this pass's own, derived from
    # what the widened settles actually cost
    assert h.ceilings and h.ceilings[0] is not None
    assert h.ceilings[0] >= result.seconds


def test_a_lag_past_the_bound_refuses_by_name_and_judges_nothing():
    """Over `STREAM_LAG_REFUSAL_S` the protocol's settles cannot absorb it
    at all, so the run refuses rather than widening into a multi-minute
    dark — the lever self-test's own bound, on the reading's own stream."""
    h = _sixteen(stream_lag_s=capture_settings.STREAM_LAG_REFUSAL_S + 0.5)
    result = h.run(layout=h.layout, instrument={})
    assert not result.ok
    assert result.refusal == "stream_lag"
    assert "delivered stream" in result.reason
    assert f"{capture_settings.STREAM_LAG_REFUSAL_S:g}s" in result.reason
    assert result.table == {} and result.decodes == []
    assert result.verdict == "refused"
    assert result.stream_lag["measured"] is True
    assert result.stream_lag["lag_s"] > capture_settings.STREAM_LAG_REFUSAL_S
    # NOT ONE PICTURE OF THE STACK WAS TAKEN, and the room was put back
    assert result.captures == []
    assert h.closed == 1
    assert set(h.activated) == set(h.deactivated) == {
        "sconce-kitchen-left", "sconce-kitchen-right", "tv-backlight"}


def test_a_lag_too_long_to_measure_at_all_refuses_rather_than_reading():
    """Past the sample window nothing crosses inside it, so there is no
    number — and a reading taken on an unmeasured lag is exactly the stored
    wrong result this exists to prevent."""
    h = _sixteen(
        stream_lag_s=capture_settings.STREAM_LAG_SAMPLE_WINDOW_S + 1.0)
    result = h.run(layout=h.layout, instrument={})
    assert not result.ok
    assert result.refusal == "stream_lag"
    assert result.stream_lag["measured"] is False
    assert result.captures == []
    assert result.table == {}


def test_a_session_with_no_grids_reads_exactly_as_it_always_did():
    """Every other test in this file hands the run a session with no grids
    ring at all. That must stay a no-op — nothing measured, nothing asked
    of the camera, nothing widened — rather than a refusal about a stream
    the double never claimed to describe."""
    h = Harness()
    assert getattr(h.session, "grids", None) is None
    result = h.run(layout=h.layout, instrument={})
    assert result.ok, result.reason
    assert result.stream_lag == {"supported": False}
    assert all(c["settle_s"] == pytest.approx(commissioning.SETTLE_S)
               for c in result.captures)


# ── A CAMERA WITH NOISE, AND A STOP (HOUS-372-10, 2026-12-26) ─────────────
#
# House's review of the fix above found two things wrong with it, and both
# are here.
#
# NOISE PASSED FOR THE LIGHT ARRIVING. The window used to end at the first
# answer `stream_lag_crossing` gave, and that function takes its plateau
# from the samples it is handed — so early in the window, when every
# post-write sample is still of the DARK room, halfway to their plateau is
# a hair above the baseline and one faintly brighter frame answered with a
# near-zero lag. The settle was then not widened at all. Measured on this
# Harness with a 0.001 grey-level wobble: 35 of 40 readings of a true
# 1.339 s lag came back too short, and 29 of 40 runs refused. The lever
# check's own Dec 23 records show the same shape on the real camera — 0.191
# and 0.044 s, with repeats that disagree, thirty-seven seconds before
# 1.533 s with repeats that agree.
#
# A STOP WAS NOT NOTICED. The measurement outlasts the 4 s `abort()` waits
# before handing the room back, and never looked at `run_abort`: a stop
# 0.5 s into a reading had the sconce go full white at 4.3 s and the room
# re-darkened from 5.8 to 8.9 s, after the night gave it back at 4.5 s.

#: The wobble House measured this against: one thousandth of a grey level
#: on each frame's own mean, which is far below anything a reading cares
#: about and was still enough to break the measurement.
_NOISE = 0.001
#: His own records' slowest-but-measurable reading, and the one House ran
#: the noisy sweep at.
_TRUE_LAG = 1.339
#: The rate the kiosk actually delivers, not the harness's own convenient
#: 30 — a slower stream puts FEWER samples in the window, which is the
#: harder case for a plateau.
_REAL_FPS = 4.33


@pytest.mark.parametrize("seed", range(12))
def test_camera_noise_no_longer_passes_for_the_light_arriving(seed):
    """Every noisy run reads 16 of 16, and the lag it measured is the real
    one rather than the first wobble above the dark room."""
    h = _sixteen(stream_lag_s=_TRUE_LAG, fps=_REAL_FPS,
                 noise=_NOISE, noise_seed=seed)
    result = h.run(layout=h.layout, instrument={})
    assert result.ok, result.reason
    numbers = _rows(result)["Pixel count seen"]["numbers"]
    assert (numbers["seen"], numbers["total"]) == (16, 16), (
        f"seed {seed}: a noisy camera {_TRUE_LAG}s behind the room read "
        f"{numbers['seen']} of {numbers['total']}")
    # the measurement itself, not just its consequence: one frame interval
    # of slack at this rate, never a near-zero answer off the dark room
    assert result.stream_lag["lag_s"] == pytest.approx(
        _TRUE_LAG, abs=1.0 / _REAL_FPS + 0.05), (
        f"seed {seed}: measured {result.stream_lag['lag_s']}s")
    assert result.stream_lag["settle_s"] > commissioning.SETTLE_S


def test_the_whole_window_is_watched_and_early_samples_are_kept():
    """WHY the fix needs both halves. The grids ring is bounded
    (`mapping_session.GRID_RING`), so at this harness's default 30 fps it
    holds only 4 s against a 6 s window: a series re-read from the ring at
    the end would be missing exactly the early samples the crossing is
    looked for among. Kept as they arrive, the answer is the real lag."""
    assert (mapping_session.GRID_RING / 30.0
            < capture_settings.STREAM_LAG_SAMPLE_WINDOW_S), (
        "this proof needs a ring shorter than the sample window")
    h = _sixteen(stream_lag_s=_TRUE_LAG, fps=30.0, noise=_NOISE)
    result = h.run(layout=h.layout, instrument={})
    assert result.ok, result.reason
    assert result.stream_lag["lag_s"] == pytest.approx(_TRUE_LAG, abs=0.1)


def test_a_stop_during_the_lag_measurement_is_honoured_at_once():
    """A stop 0.5 s in: the hold closes there and then, the lit step is
    never written, and nothing re-darkens the room afterwards — the room
    the night is handing back stays handed back."""
    h = _sixteen(stream_lag_s=_TRUE_LAG, abort_at=0.5)
    result = h.run(layout=h.layout, instrument={})
    assert not result.ok
    assert result.refusal == "aborted"
    assert h.abort_reason in result.reason
    # the hold was released, once, and the probe's own dark step is the
    # ONLY thing ever written: no full-white sconce, and no re-darken after
    assert h.closed == 1
    assert len(h.write_log) == 1
    lit = [w for _at, writes in h.write_log for w in writes
           if w.get("effect_type") == commissioning.PATTERN_EFFECT_TYPE]
    assert lit == [], "the lit step must never have been written"
    assert h.write_log[0][0] <= 0.5, "and nothing was written after the stop"
    # nothing was read and nothing claimed
    assert result.captures == [] and result.table == {}
    assert set(h.activated) == set(h.deactivated) == {
        "sconce-kitchen-left", "sconce-kitchen-right", "tv-backlight"}


def test_a_stop_inside_the_sample_window_is_honoured_too():
    """The other half of the same loop: the pre-roll is past, the lit step
    HAS been written, and the stop still ends the run at once rather than
    watching out the remaining window and then reading a stack."""
    pre_roll = (capture_settings.STREAM_LAG_REFUSAL_S
                + capture_settings.STREAM_LAG_BASELINE_S)
    h = _sixteen(stream_lag_s=_TRUE_LAG, abort_at=pre_roll + 0.5)
    result = h.run(layout=h.layout, instrument={})
    assert not result.ok and result.refusal == "aborted"
    assert h.closed == 1
    assert result.captures == []
    # it stopped inside the window, not after it
    assert h.t < pre_roll + capture_settings.STREAM_LAG_SAMPLE_WINDOW_S


def test_an_unexpected_error_in_the_measurement_still_releases_the_room():
    """Not a refusal and not a stop — a bug. The hold the probe opened is
    still this run's to release, because the per-pass `finally` that would
    have done it belongs to a loop a raising probe never reaches."""
    h = _sixteen(stream_lag_s=_TRUE_LAG)

    async def boom(*_a, **_k):
        raise RuntimeError("the measurement broke")

    real = commissioning.stream_lag.measure
    commissioning.stream_lag.measure = boom
    try:
        with pytest.raises(RuntimeError, match="the measurement broke"):
            h.run(layout=h.layout, instrument={})
    finally:
        commissioning.stream_lag.measure = real
    assert h.closed == 1, "the room was left dark under the pattern lamp"
    assert set(h.activated) == set(h.deactivated) == {
        "sconce-kitchen-left", "sconce-kitchen-right", "tv-backlight"}
