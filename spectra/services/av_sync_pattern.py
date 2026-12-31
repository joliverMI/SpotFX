"""AV-sync FLASH PATTERN driver — the LIGHT REFERENCE for a precise
measurement: drives every live virtual through a short, RANDOM-timed
on/off white pattern over SPECTRA's one write seam (fx_seam), recording
the server monotonic time of every edge, then lands the room back
EXACTLY where it was.

Why a pattern at all: the passive reference (the show's own executor
writes, av_sync_session.ShowReference) is free but weak — a 20 s drift
glide has no edge, a colour change may not move luminance, and the
engine can't know which writes the camera can see. A dozen seconds of
crisp random edges is what turns "a number" into "a number with a tight,
stated error bar". Random holds (150-450 ms, av_sync_correlate.
random_edge_schedule) are load-bearing: a periodic flash correlates
equally well at every multiple of its period and is REFUSED as ambiguous
by the correlator — by design, not by accident.

THE ROOM-SAFETY CONTRACT (mirrors room_preview.py / flare_preview_hold.py):
  * snapshot = EXACTLY what fx_seam.get_virtuals() read the instant the
    pattern started (type + config per virtual), replayed verbatim via
    fx_seam.apply_writes(transition_ms=REVERT_TRANSITION_MS) on revert —
    the same 1 ms "retarget any dangling tween" convention
    flare_preview_hold established; never transition_ms=0.
  * preview_pause armed for the pattern's duration (+ margin), so the
    show's own automatic scene/response/set changes can't land mid-
    pattern and corrupt the reference; cleared on revert.
  * bounded BY CONSTRUCTION: MAX_DURATION_S caps one run; nothing a
    client sends can extend a running pattern — a new run is a new,
    explicit start after the previous one reverted.
  * the snapshot is persisted (AV_SYNC_PATTERN_FILE) the instant a run
    starts and cleared on revert; recover_stale_pattern() (spectra/app.py
    lifespan, after resume_own_room) lands a leftover snapshot back at
    startup — a restart mid-pattern must not strand the room white.
  * exactly one run at a time (a room has one Admiral); start() while a
    run is live reverts the old one first, like room_preview.

What a flash IS: the first write switches each virtual to the vendored
`singleColor` effect at PATTERN_COLOR (one type switch), then every edge
writes only `brightness` 0.0/PATTERN_BRIGHTNESS on that same type — a
config merge, no further type switches, landing on the next render frame
(transition_ms=1, fx_executor's own JUMP_MS convention). The edge time
recorded is the midpoint of [before the write call, after it returned];
the half-width is kept per edge (`write_half_width_s`) and folded into
the confidence statement as the write-landing uncertainty.

Which virtuals: by default every virtual fx_seam.get_virtuals() reports
ACTIVE with an effect — the phone only measures what its camera can see,
so flashing the whole room and letting him AIM is the feature (point at
the crystal, point at the sconces).

PER-DEVICE TARGETING (2026-08-28, the per-device latency measurement): a
run can be narrowed to ONE device with `device_id=` — the driver resolves
it to the virtuals whose segments name that device and flashes only
those, with every other virtual left ALONE (not snapshotted, not written,
not reverted; it keeps playing the show). That makes a run measure one
fixture's own path, and the DIFFERENCE between two devices' runs is their
relative latency, because the whole shared audio path cancels in the
subtraction. This is the "later per-category selector" the original note
called a one-line filter here — taken.

ON THE OTHER ENGINE'S HOLD. While the ownership record names `engine`,
that engine takes no write outside a show's turn, so the flash draws on
its hold instead (spectra/services/engine_hold.py): it holds the lights
it flashes, draws them white at PATTERN_BRIGHTNESS or black on each edge,
and ends the hold, so the show underneath is never changed and there is
no snapshot to land back. The lights are every device that backs a
virtual the room drives, or the one device a narrowed run names; a dummy
device reaches no light and is left out, and so is a light the house has
off or lent (rule 1.74). The flash is not scaled by the house levels: it
is a measurement, drawn as bright as today's engine draws it. An edge is
the moment the picture was asked for (on today's engine, the middle of the
write that asks for it); `engine_wait_s` keeps how long the engine took to
send each picture. A draw the engine refuses because the hold ended stops
the run, and `stopped_because` says why for the page.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import tempfile
import time
from dataclasses import dataclass, field
from typing import Callable, Optional

from spectra import config, engine_port
from spectra.engine_port.remote import RemoteEngine
from spectra.services import device_usage, engine_hold, held_preview
from spectra.services.av_sync_correlate import random_edge_schedule

logger = logging.getLogger(__name__)

DEFAULT_DURATION_S = 12.0
MAX_DURATION_S = 30.0
PAUSE_MARGIN_S = 5.0
REVERT_TRANSITION_MS = 1
EDGE_TRANSITION_MS = 1
PATTERN_EFFECT_TYPE = "singleColor"
PATTERN_COLOR = "#ffffff"
PATTERN_BRIGHTNESS = 0.85
#: The flash's white as a held picture's pixel.
HELD_WHITE = [round(255 * PATTERN_BRIGHTNESS)] * 3


@dataclass
class PatternRun:
    seed: int
    started_at: float                     # server monotonic, first write
    duration_s: float
    virtual_ids: list[str]
    device_id: Optional[str] = None       # set when this run flashed ONE device
    edges: list[tuple[float, int]] = field(default_factory=list)   # (t_server, state)
    write_half_width_s: list[float] = field(default_factory=list)
    finished_at: Optional[float] = None
    aborted: bool = False
    #: the lights the other engine's hold covered; empty on today's engine
    lights: list[str] = field(default_factory=list)
    #: seconds from asking for each edge to the engine sending it (hold only)
    engine_wait_s: list[float] = field(default_factory=list)
    #: why the run ended early, for the page
    stopped_because: Optional[str] = None

    @property
    def done(self) -> bool:
        return self.finished_at is not None

    def as_dict(self) -> dict:
        return {
            "seed": self.seed, "started_at": self.started_at,
            "duration_s": self.duration_s, "virtual_ids": list(self.virtual_ids),
            "device_id": self.device_id,
            "edge_count": len(self.edges), "done": self.done, "aborted": self.aborted,
            "max_write_half_width_ms": (round(max(self.write_half_width_s) * 1000, 1)
                                        if self.write_half_width_s else None),
            "lights": list(self.lights),
            "max_engine_wait_ms": (round(max(self.engine_wait_s) * 1000, 1)
                                   if self.engine_wait_s else None),
            "stopped_because": self.stopped_because,
        }


class PatternDriver:
    """One driver per process (module-level `driver` below); tests build
    their own with fake seams."""

    def __init__(self, *, get_virtuals: Callable | None = None,
                 apply_writes: Callable | None = None,
                 clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], "asyncio.Future"] | None = None) -> None:
        self._get_virtuals = get_virtuals
        self._apply_writes = apply_writes
        self._hold: Optional[engine_hold.PreviewHold] = None
        self._clock = clock
        self._sleep = sleep or asyncio.sleep
        self._lock = asyncio.Lock()
        self._snapshot: dict[str, dict] | None = None
        self._run: Optional[PatternRun] = None
        self._task: Optional[asyncio.Task] = None
        self._on_edge: Optional[Callable[[float, int], None]] = None
        self._on_done: Optional[Callable[[PatternRun], None]] = None

    # ── seams ─────────────────────────────────────────────────────────────
    async def _virtuals(self) -> dict:
        if self._get_virtuals is not None:
            return await self._get_virtuals()
        from spectra.services import fx_seam
        return await fx_seam.get_virtuals()

    async def _write(self, writes: list[dict], transition_ms: int) -> None:
        if self._apply_writes is not None:
            await self._apply_writes(writes, transition_ms=transition_ms)
            return
        await engine_port.apply_writes(writes, transition_ms=transition_ms)

    # ── status ────────────────────────────────────────────────────────────
    @property
    def active(self) -> bool:
        return self._snapshot is not None or (self._hold is not None and self._hold.active)

    @property
    def run(self) -> Optional[PatternRun]:
        return self._run

    def status(self) -> dict:
        return {"active": self.active,
                "run": self._run.as_dict() if self._run else None}

    # ── start / stop ──────────────────────────────────────────────────────
    async def start(self, *, duration_s: float = DEFAULT_DURATION_S, seed: int | None = None,
                    device_id: str | None = None,
                    on_edge: Callable[[float, int], None] | None = None,
                    on_done: Callable[[PatternRun], None] | None = None) -> PatternRun:
        """Flash the room, or — with device_id — only the virtuals that one
        device backs. A narrowed run touches nothing else: the snapshot,
        the writes and the revert all cover exactly the virtuals in scope,
        so the rest of the room keeps playing the show."""
        duration_s = float(min(max(1.0, duration_s), MAX_DURATION_S))
        seed = int(seed if seed is not None else (time.time_ns() % (2 ** 31)))
        # a live run is cancelled OUTSIDE the lock: its own finally block
        # reverts under the lock, so awaiting it while holding the lock
        # would deadlock (found by tests/test_av_sync_session.py, not in
        # his room)
        await self._cancel_run()
        engine = self._held_by()
        if engine is not None:
            return await self._start_on_hold(engine, duration_s, seed, device_id,
                                             on_edge, on_done)
        async with self._lock:
            if self._snapshot is not None or self._hold is not None:
                await self._revert_locked("restart")
            live = await self._virtuals()
            in_scope: Optional[set[str]] = None
            if device_id is not None:
                in_scope = set(await virtuals_for_device(device_id))
                if not in_scope:
                    raise RuntimeError(
                        f"device {device_id!r} has no virtual rendering onto "
                        f"it — nothing to flash")
            snapshot: dict[str, dict] = {}
            for vid, v in (live or {}).items():
                if in_scope is not None and vid not in in_scope:
                    continue
                eff = (v or {}).get("effect") or {}
                if not (v or {}).get("active", True) or not eff.get("type"):
                    continue
                snapshot[vid] = {"type": eff["type"], "config": dict(eff.get("config") or {})}
            if not snapshot:
                raise RuntimeError(
                    (f"device {device_id!r} is not rendering anything right "
                     f"now — nothing to flash") if device_id is not None else
                    "no active virtual with an effect to flash — "
                    "is Disco Lights driving the room?")
            self._snapshot = snapshot
            _save_snapshot(snapshot)
            from spectra.services import preview_pause
            preview_pause.start(duration_s + PAUSE_MARGIN_S)
            self._on_edge = on_edge
            self._on_done = on_done
            self._run = PatternRun(seed=seed, started_at=self._clock(), duration_s=duration_s,
                                   virtual_ids=sorted(snapshot), device_id=device_id)
            self._task = asyncio.create_task(self._drive(self._run),
                                             name="spectra-av-sync-pattern")
            return self._run

    def _held_by(self) -> Optional[RemoteEngine]:
        """The other engine, when the flash draws on its hold. A driver
        built with its own seams is today's engine's."""
        if self._get_virtuals is not None or self._apply_writes is not None:
            return None
        engine = engine_port.light_engine()
        return engine if isinstance(engine, RemoteEngine) else None

    async def _start_on_hold(self, engine: RemoteEngine, duration_s: float, seed: int,
                             device_id: Optional[str],
                             on_edge: Callable[[float, int], None] | None,
                             on_done: Callable[[PatternRun], None] | None) -> PatternRun:
        async with self._lock:
            if self._snapshot is not None or self._hold is not None:
                await self._revert_locked("restart")
            house = engine_hold.house_now()
            pixels = await held_lights(engine, device_id)
            if not pixels:
                raise RuntimeError(
                    (f"device {device_id!r} has no virtual rendering onto it — "
                     f"nothing to flash") if device_id is not None else
                    "no light backs a virtual the room drives — nothing to flash")
            lit = await engine_hold.house_levels(engine, pixels)
            pixels = {light: count for light, count in pixels.items() if light in lit}
            if not pixels:
                raise engine_hold.HoldRefused(
                    "The house has that light off or lent, so the flash leaves it alone."
                    if device_id is not None else
                    "The house has every light off or lent, so there is nothing to flash.")
            hold = await engine_hold.open_preview(
                "the AV Sync flash", list(pixels), house=house, at_full=True,
                seconds=duration_s + PAUSE_MARGIN_S,
                engine=engine, clock=self._clock, sleep=self._sleep)
            self._hold = hold
            self._on_edge = on_edge
            self._on_done = on_done
            self._run = PatternRun(seed=seed, started_at=self._clock(), duration_s=duration_s,
                                   virtual_ids=[], device_id=device_id,
                                   lights=sorted(pixels))
            self._task = asyncio.create_task(self._drive_on_hold(self._run, hold, pixels, lit),
                                             name="spectra-av-sync-pattern")
            return self._run

    async def _drive_on_hold(self, run: PatternRun, hold: "engine_hold.PreviewHold",
                             pixels: dict[str, int], levels: dict) -> None:
        # The flash draws every pixel the house leaves lit at full, as today's
        # engine flashes it; a bulb the house has off stays black.
        white = {light: [HELD_WHITE if level > 0 else [0, 0, 0]
                         for level in engine_hold.pixel_levels(levels[light], count)]
                 for light, count in pixels.items()}
        schedule = random_edge_schedule(run.seed, run.duration_s)

        async def draw(state: int) -> float:
            # A held light left out of a picture is black.
            reply = await hold.draw(white if state else {})
            if not reply.ok:
                raise _HoldLost(engine_hold.refused(reply.refusal, "draw the flash"))
            return float((reply.result or {}).get("sent_steady_s", self._clock()))

        try:
            await draw(0)
            t_start = self._clock()
            run.started_at = t_start
            for t_off, state in schedule:
                delay = t_start + t_off - self._clock()
                if delay > 0:
                    await self._sleep(delay)
                asked = self._clock()
                sent = await draw(state)
                run.edges.append((asked, int(state)))
                run.write_half_width_s.append(0.0)
                run.engine_wait_s.append(max(0.0, sent - asked))
                if self._on_edge is not None:
                    try:
                        self._on_edge(asked, int(state))
                    except Exception:
                        logger.exception("av_sync pattern: on_edge callback failed")
            tail = self._clock() - run.edges[-1][0] if run.edges else 0.0
            if tail < 0.3:
                await self._sleep(0.3 - tail)
        except asyncio.CancelledError:
            run.aborted = True
            raise
        except _HoldLost as lost:
            run.aborted = True
            run.stopped_because = str(lost)
            logger.warning("av_sync pattern: the hold was lost — %s", lost)
        except Exception:
            run.aborted = True
            logger.exception("av_sync pattern: drive on the hold failed — ending it")
        finally:
            run.finished_at = self._clock()
            async with self._lock:
                if self._run is run:
                    await self._revert_locked("aborted" if run.aborted else "done",
                                              from_task=True)
            if self._on_done is not None:
                try:
                    self._on_done(run)
                except Exception:
                    logger.exception("av_sync pattern: on_done callback failed")

    async def stop(self) -> None:
        """Abort a running pattern (its finally block reverts) or, with no
        task alive, revert any held snapshot directly. Idempotent."""
        if await self._cancel_run():
            return
        async with self._lock:
            await self._revert_locked("stop")

    async def _cancel_run(self) -> bool:
        task, self._task = self._task, None
        if task is None or task.done() or task is asyncio.current_task():
            return False
        task.cancel()
        try:
            await task
        except (asyncio.CancelledError, Exception):
            pass
        return True

    async def _drive(self, run: PatternRun) -> None:
        vids = run.virtual_ids
        schedule = random_edge_schedule(run.seed, run.duration_s)
        try:
            # one type switch up front (state ON), then brightness-only edges
            await self._write([{"virtual_id": vid, "effect_type": PATTERN_EFFECT_TYPE,
                                "config": {"color": PATTERN_COLOR,
                                           "brightness": 0.0}} for vid in vids],
                              transition_ms=0)
            t_start = self._clock()
            run.started_at = t_start
            for t_off, state in schedule:
                due = t_start + t_off
                delay = due - self._clock()
                if delay > 0:
                    await self._sleep(delay)
                before = self._clock()
                await self._write([{"virtual_id": vid, "effect_type": PATTERN_EFFECT_TYPE,
                                    "config": {"color": PATTERN_COLOR,
                                               "brightness": PATTERN_BRIGHTNESS if state else 0.0}}
                                   for vid in vids], transition_ms=EDGE_TRANSITION_MS)
                after = self._clock()
                mid = 0.5 * (before + after)
                run.edges.append((mid, int(state)))
                run.write_half_width_s.append(0.5 * (after - before))
                if self._on_edge is not None:
                    try:
                        self._on_edge(mid, int(state))
                    except Exception:
                        logger.exception("av_sync pattern: on_edge callback failed")
            # close the final hold so the last edge has a defined end
            tail = self._clock() - run.edges[-1][0] if run.edges else 0.0
            if tail < 0.3:
                await self._sleep(0.3 - tail)
        except asyncio.CancelledError:
            run.aborted = True
            raise
        except Exception:
            run.aborted = True
            logger.exception("av_sync pattern: drive failed — reverting")
        finally:
            run.finished_at = self._clock()
            async with self._lock:
                if self._run is run:
                    await self._revert_locked("done", from_task=True)
            if self._on_done is not None:
                try:
                    self._on_done(run)
                except Exception:
                    logger.exception("av_sync pattern: on_done callback failed")

    async def _revert_locked(self, reason: str, *, from_task: bool = False) -> None:
        """Caller holds _lock and has already cancelled any drive task
        (or IS the drive task's finally block, from_task=True). Writes the
        snapshot back, clears the pause + the persisted file. Idempotent."""
        snap = self._snapshot
        self._snapshot = None
        if from_task:
            self._task = None
        hold, self._hold = self._hold, None
        if hold is not None:
            # Nothing was written under the hold: ending it shows the show.
            await hold.end("the flash finished" if reason == "done" else "the flash was stopped")
            logger.info("av_sync pattern: ended its hold on %d light(s) (%s)",
                        len(hold.lights), reason)
            return
        from spectra.services import preview_pause
        preview_pause.clear()
        _clear_snapshot_file()
        if not snap:
            return
        writes = [{"virtual_id": vid, "effect_type": s["type"], "config": s["config"]}
                  for vid, s in snap.items()]
        try:
            await self._write(writes, transition_ms=REVERT_TRANSITION_MS)
        except Exception:
            logger.exception("av_sync pattern: revert (%s) failed for %s", reason, sorted(snap))
        logger.info("av_sync pattern: reverted %d virtual(s) (%s)", len(snap), reason)


class _HoldLost(RuntimeError):
    """The engine refused a draw: the hold ended or was taken."""


async def held_lights(engine: RemoteEngine, device_id: Optional[str] = None) -> dict[str, int]:
    """{light: pixel count} the flash holds on the other engine, as that
    engine's own light settings name, size and group them: each light that
    backs a group the room drives, or only `device_id`. A dummy device
    reaches no light, so it is never held. The groups and their segments are
    that engine's; which of them the room drives is read from this
    process's own categories and stored scenes
    (room_topology.genuinely_driven_virtual_ids), so a group renamed on the
    new system only counts once they name it."""
    layout = await held_preview.engine_layout(engine)
    backs: dict[str, list[str]] = {}
    for group in layout["virtuals"]:
        for segment in group["segments"]:
            backs.setdefault(segment[0], []).append(group["id"])
    entries = [{**entry, "virtuals": backs[entry["id"]]} for entry in layout["devices"]
               if entry.get("type") != "dummy" and entry["id"] in backs]
    pixels: dict[str, int] = {}
    for entry in device_usage.annotate(entries):
        light = entry["id"]
        if device_id is not None and light != device_id:
            continue
        if device_id is None and not entry["in_use"]:
            continue
        count = int((entry.get("config") or {}).get("pixel_count") or 0)
        if count > 0:
            pixels[light] = count
    return pixels


# ── device -> virtuals (the per-device targeting) ─────────────────────────

async def virtuals_for_device(device_id: str) -> list[str]:
    """The virtual ids whose segments name this device — resolved through
    the device console so there is ONE definition of that mapping (the same
    one the device page shows), and so it answers with the room up or
    down."""
    from spectra.engine_port import light_engine
    listing = await light_engine().lights()
    for entry in listing.get("devices") or []:
        if entry.get("id") == device_id:
            return list(entry.get("virtuals") or [])
    return []


# ── snapshot persistence (restart safety) ─────────────────────────────────

def _save_snapshot(snapshot: dict) -> None:
    path = config.AV_SYNC_PATTERN_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    record = {"snapshot": snapshot, "started_at": time.time()}
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(record, fh, indent=2)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _load_snapshot() -> dict | None:
    path = config.AV_SYNC_PATTERN_FILE
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8")).get("snapshot")
    except Exception:
        logger.exception("av_sync pattern: unreadable snapshot %s — treating as empty", path)
        return None


def _clear_snapshot_file() -> None:
    try:
        config.AV_SYNC_PATTERN_FILE.unlink()
    except FileNotFoundError:
        pass


driver = PatternDriver()


async def recover_stale_pattern(apply_writes: Callable | None = None) -> bool:
    """Startup: a snapshot still on disk means a pattern was running when
    the process died — nothing else can legitimately own one, so it is
    unconditionally stale. Land it back, clear the file. Mirrors
    flare_preview_hold.recover_stale_hold (not age-gated, same reason)."""
    snap = _load_snapshot()
    if not snap:
        return False
    writes = [{"virtual_id": vid, "effect_type": s["type"], "config": s["config"]}
              for vid, s in snap.items()]
    try:
        if apply_writes is not None:
            await apply_writes(writes, transition_ms=REVERT_TRANSITION_MS)
        else:
            await engine_port.apply_writes(writes, transition_ms=REVERT_TRANSITION_MS)
        logger.warning("av_sync pattern: recovered a stale pre-pattern snapshot at startup "
                       "(%d virtual(s)) — landed back", len(snap))
    except Exception:
        logger.exception("av_sync pattern: stale snapshot recovery write failed for %s",
                         sorted(snap))
    _clear_snapshot_file()
    return True
