"""A repeatable dark run of the music engine over a whole song, logging every
call that would reach the lights.

`run(scenario)` returns the log as text; the expected logs are
tests/fixtures/engine_writes/, rewritten by `python tests/engine_run.py
--update` after a change that is meant to change what the lights are told.
`python tests/engine_run.py --draws <scenario>` prints every draw up to the
second write, to compare two machines that record different logs.
Each run is its own interpreter, because the engine is a set of
module singletons and because the run takes over the process: a fake clock that
only moves when the event loop has nothing left to do, seeded chance, storage in
a temp folder, and a guard that refuses any network connection or child
process and any file beyond the tracked ones it names. The engine itself is the production wiring in
spectra/services/engine.py, fed by the bridge's own "state" messages.

One log line is `<ms since song start> <call> <arguments as JSON>`:

  facade <METHOD> <path>    every fx.facade.handle call, reads included
  exec glide|jump           the RecordingExecutor's own record of a write
  <fx module>.<function>    every per-light output call (MUTATORS below); the
                            songs here make none

The engine runs on a FacadeExecutor, a RecordingExecutor that also makes the
facade call a live room would get, over a facade model that holds only what
each virtual was last told.

The trigger clock polls every TICK_MS here instead of every 200 ms, so that a
trigger aimed 10 ms earlier is written 10 ms earlier in the log.
"""
from __future__ import annotations

import asyncio
import colorsys
import concurrent.futures
import hashlib
import inspect
import json
import logging
import math
import os
import random
import secrets
import selectors
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path
from stat import S_ISDIR
from typing import Optional

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "tests" / "fixtures"

SEED = 20261227
TICK_MS = 10
#: how often SpotFX's "state" broadcast reaches the bridge
STATE_EVERY_MS = 1000

EXPECTED = FIXTURES / "engine_writes"

#: {name: (song title, fixture, song uri or None for the fixture's own, scene-change mode,
#: (force scene from ms, to ms, scene name) or None)}
SCENARIOS = {
    "fina_analysed": ("FINA", "fina_planned_scene_changes.json", None, "analysed", None),
    "millones_full": ("100 Millones", "millones_drop_switch.json", None, "full", None),
    "popoff_full": ("Pop Off", "drop_panel_his_rows.json",
                    "spotify:track:4PolqZLqReEqc3yURJtzc4", "full", None),
    "dopamine_full": ("Dopamine", "drop_panel_his_rows.json",
                      "spotify:track:7vFKcXQ39f74XNrZmXADIT", "full", None),
    "fina_forced_scene": ("FINA", "fina_planned_scene_changes.json", None, "full",
                          (40_000, 120_000, "Squiggles V2")),
}

CATEGORIES = {
    "Matrix": ["crystal-mapper"],
    "Strips": ["tv-mapper"],
    "Singles": ["hues", "single-color-effect"],
}

#: Every public function of the per-light output modules is in one of these
#: two, and tests/test_engine_write_golden.py fails on one that is in neither:
#: a new way to change a light must be logged before it can be used.
MUTATORS = {
    "background_fade": {"set_default_s", "fading"},
    "device_output": {"suspend", "set_state", "set_level",
                      "flash", "clear", "clear_all", "prune", "set_withheld",
                      "clear_withheld", "set_send_on_change",
                      "clear_flush_tracking"},
    "device_rate": {"set_caps", "clear", "set_park_idle"},
    "device_timing": {"apply_offsets", "clear"},
    "hue_freeze": {"set_pending", "consume", "take_consumed", "clear"},
    "pulse_modulation": {"set_mod", "clear", "prune", "suspend"},
    "virtual_gain_mask": {"apply_masks", "set_mask", "clear"},
}
#: reads, clock seams, pure arithmetic, and the render thread's own per-frame
#: calls
READERS = {
    "background_fade": {"default_s", "duration_s", "path", "at"},
    "device_output": {"set_clock", "reset_clock", "set_scale_provider", "now",
                      "suspended",
                      "suspended_scope", "target", "withheld", "is_withheld",
                      "snapshot", "send_on_change_s", "send_on_change_setting",
                      "apply", "last_flush_zero", "last_flush_at"},
    "device_rate": {"caps", "park_idle", "active", "cap_for", "effective_rate",
                    "takes_no_frames", "idle", "rate_for", "sleep_interval"},
    "device_timing": {"delay_s", "offsets", "delays_ms", "now", "set_clock"},
    "hue_freeze": {"pending"},
    "pulse_modulation": {"get", "suspended", "snapshot", "set_clock"},
    "virtual_gain_mask": {"mask_for", "note_length_mismatch", "lengths", "stats"},
}


def public_functions(module) -> set[str]:
    return {name for name, fn in vars(module).items()
            if not name.startswith("_") and inspect.isfunction(inspect.unwrap(fn))
            and inspect.unwrap(fn).__module__ == module.__name__}


def difference(scenario: str, log: str) -> Optional[str]:
    """None when `log` is the expected file byte for byte; otherwise the song
    and the first write that differs."""
    expected = (EXPECTED / f"{scenario}.log").read_text(encoding="utf-8")
    if log == expected:
        return None
    was, now = expected.splitlines(), log.splitlines()
    at = next((i for i, (a, b) in enumerate(zip(was, now)) if a != b),
              min(len(was), len(now)))
    line = lambda lines: lines[at] if at < len(lines) else "(the log ends here)"
    return (f"{SCENARIOS[scenario][0]} ({scenario}): write {at + 1} differs "
            f"from tests/fixtures/engine_writes/{scenario}.log\n"
            f"  expected: {line(was)}\n  got:      {line(now)}")


def run_all(runs: dict[str, dict]) -> dict[str, str]:
    """{key: keyword arguments of `run`} -> {key: log}, side by side."""
    workers = min(len(runs), os.cpu_count() or 1)
    with concurrent.futures.ThreadPoolExecutor(workers) as pool:
        futures = {key: pool.submit(run, **kwargs) for key, kwargs in runs.items()}
        return {key: future.result() for key, future in futures.items()}


def run(scenario: str, *, shift: Optional[tuple[int, int]] = None,
        probe: bool = False, hash_seed: str = "0",
        read: Optional[str] = None, draws: bool = False,
        stir: bool = False) -> str:
    """The write log of one scenario. `shift` = (index, ms) moves one of the
    song's stored triggers by that much (its trigger_offset_ms); `probe` adds
    one per-light output call of each logged module, and the first draw of
    every source of chance, at the start; `read` makes the run open that file,
    to show the guard refusing it; `draws` adds a line for every generator
    made and every draw, to find where two machines part; `stir` draws from
    every shared source before the engine is imported, as a library may."""
    with tempfile.TemporaryDirectory(prefix="engine-run-") as tmp:
        out = Path(tmp) / "writes.log"
        env = {"PATH": "/usr/bin:/bin", "HOME": tmp,
               "PYTHONHASHSEED": hash_seed, "TZ": "UTC", "LANG": "C.UTF-8",
               "SPECTRA_STORAGE_DIR": str(Path(tmp) / "spectra")}
        args = [sys.executable, str(Path(__file__).resolve()), scenario, str(out),
                json.dumps({"shift": shift, "probe": probe, "read": read,
                            "draws": draws, "stir": stir})]
        done = subprocess.run(args, env=env, cwd=tmp, capture_output=True,
                              text=True, timeout=600)
        if done.returncode != 0:
            raise AssertionError(f"engine run {scenario} failed:\n{done.stderr[-4000:]}")
        return out.read_text(encoding="utf-8")


# ── everything below runs in the child interpreter ──────────────────────────

class _Clock:
    """Integer nanoseconds, so that advancing it never accumulates float error."""

    def __init__(self) -> None:
        self.start = self.ns = 1_000 * 10**9

    def advance(self, seconds: float) -> None:
        self.ns += max(1, math.ceil(seconds * 1e9))

    def ms(self) -> int:
        return round((self.ns - self.start) / 1e6)


def _install_clock() -> _Clock:
    # Before any engine import: `clock=time.monotonic` defaults bind at
    # definition time.
    clock = _Clock()
    epoch_ns = 1_800_000_000 * 10**9
    time.monotonic = time.perf_counter = lambda: clock.ns / 1e9
    time.monotonic_ns = time.perf_counter_ns = lambda: clock.ns
    time.time = lambda: (epoch_ns + clock.ns) / 1e9
    time.time_ns = lambda: epoch_ns + clock.ns
    return clock


class _Chance:
    """Every generator gets its own stream, named by the module that asked for
    it and how many it asked for before. One shared stream would let a draw
    anywhere, such as a library's at import, change what every generator made
    after it draws, and so differ between machines."""

    #: modules that only pass a request on: the caller is above them
    PASSING = ("random", "secrets", "uuid", "numpy")

    def __init__(self) -> None:
        self.base = random.Random
        self.counts: dict[str, int] = {}
        self.entropy: dict = {}
        #: (kind, detail) of every generator made and every draw, for --draws
        self.note = lambda kind, detail: None

    def seed_for(self, name: str) -> int:
        return int.from_bytes(hashlib.sha256(f"{SEED}|{name}".encode()).digest()[:8], "big")

    def caller(self) -> tuple[str, str]:
        frame = sys._getframe(2)
        while frame.f_back and str(frame.f_globals.get("__name__")).split(".")[0] in self.PASSING:
            frame = frame.f_back
        name = str(frame.f_globals.get("__name__"))
        return name, f"{name}:{frame.f_lineno}"

    def urandom(self, n: int) -> bytes:
        name, where = self.caller()
        if name not in self.entropy:
            self.entropy[name] = self.base(self.seed_for(f"urandom|{name}"))
        drawn = self.entropy[name].randbytes(n)
        self.note("urandom", [where, drawn.hex()])
        return drawn

    def install(self) -> None:
        chance = self

        class Seeded(chance.base):
            def __init__(self, x=None):
                self.name = None
                if x is None:
                    name, where = chance.caller()
                    n = chance.counts[name] = chance.counts.get(name, 0) + 1
                    self.name = f"{name}#{n}"
                    x = chance.seed_for(f"Random|{self.name}")
                    chance.note("made", [self.name, where])
                super().__init__(x)

            def random(self):
                value = super().random()
                chance.note("draw", [self.name, chance.caller()[1], value])
                return value

            def getrandbits(self, k):
                value = super().getrandbits(k)
                chance.note("draw", [self.name, chance.caller()[1], value])
                return value

        random.Random = Seeded
        # Every operating-system draw ends in one of these two: os.urandom
        # serves uuid4, random._urandom serves SystemRandom and so all of
        # `secrets`, which is also where numpy seeds an unseeded generator.
        os.urandom = random._urandom = self.urandom
        self.reseed()

    def reseed(self) -> None:
        """The two process-wide generators, which anything may draw from while
        it is imported: called again once every import is done."""
        import numpy
        random.seed(SEED)
        numpy.random.seed(SEED)


def _first_draws() -> dict:
    """One draw from every source of chance, for the probe log."""
    import numpy
    return {
        "random": random.random(),
        "Random": random.Random().random(),
        "SystemRandom": random.SystemRandom().random(),
        "secrets.choice": secrets.choice(range(10**6)),
        "secrets.token_bytes": secrets.token_bytes(4).hex(),
        "secrets.token_urlsafe": secrets.token_urlsafe(6),
        "os.urandom": os.urandom(4).hex(),
        "uuid4": str(uuid.uuid4()),
        "numpy.random": float(numpy.random.random()),
        "default_rng": int(numpy.random.default_rng().integers(10**9)),
    }


class _Guard:
    """A run depends on the tracked files and nothing else on the machine: it
    reaches no network or child process, and names any file it opens, lists or
    looks for beyond the code, DATA, the Python installation and its own temp
    folder. A new data file the engine needs is added to DATA."""

    DATA = {"config/effect_params.json",
            "tests/fixtures/drop_colour_his_sets.json",
            "tests/fixtures/pre_drop/his_scenes.json",
            *(f"tests/fixtures/{row[1]}" for row in SCENARIOS.values())}
    #: the serial-port scan an import makes; nothing the engine tells the
    #: lights comes from it
    DEVICES = ("/dev/", "/sys/")

    def __init__(self, tmp: str) -> None:
        self.own = (tmp, sys.prefix, sys.base_prefix, sys.exec_prefix)
        self.strayed: set[str] = set()

    def install(self) -> None:
        stat_ = os.stat

        def is_dir(path: str) -> bool:
            try:
                return S_ISDIR(stat_(path).st_mode)
            except OSError:
                return False

        self._is_dir = is_dir
        for name in ("stat", "lstat"):
            def watched(path, *args, _real=getattr(os, name), **kwargs):
                self.allows(path)
                return _real(path, *args, **kwargs)
            setattr(os, name, watched)
        sys.addaudithook(self._audit)

    def allows(self, path) -> bool:
        if not isinstance(path, (str, bytes, os.PathLike)):
            return True
        full = os.path.abspath(os.fsdecode(path))
        if any(full == d or full.startswith(d.rstrip("/") + "/") for d in self.own):
            return True
        if (full + "/").startswith(self.DEVICES):
            return True
        root = str(ROOT)
        # Resolving a path looks at each folder above it.
        if any(d.startswith(full.rstrip("/") + "/") for d in (root, *self.own)):
            return True
        if full == root or full.startswith(root + "/"):
            relative = os.path.relpath(full, root)
            if (relative in self.DATA or full.endswith((".py", ".pyc", ".so"))
                    or "__pycache__" in relative or self._is_dir(full)):
                return True
        self.strayed.add(full)
        return False

    def _audit(self, event: str, args) -> None:
        if event in ("socket.connect", "socket.sendto", "socket.getaddrinfo",
                     "subprocess.Popen", "os.system"):
            raise RuntimeError(f"engine run reached outside the process: {event} {args!r}")
        if event in ("open", "os.listdir", "os.scandir", "os.mkdir", "os.remove",
                     "os.rename") and not self.allows(args[0]):
            raise RuntimeError(f"engine run touched a file it may not: {args[0]}")


class _Loop(asyncio.SelectorEventLoop):
    """Time passes only when nothing is ready to run, and worker-thread jobs
    run inline, so the order of every callback depends on the clock alone."""

    def __init__(self, clock: _Clock) -> None:
        selector = selectors.DefaultSelector()
        real_select = selector.select

        def select(timeout=None):
            if timeout is None:
                raise RuntimeError("engine run stalled: nothing left to wake it")
            events = real_select(0)
            if not events and timeout > 0:
                clock.advance(timeout)
            return events

        selector.select = select
        super().__init__(selector)

    def run_in_executor(self, executor, func, *args):
        done = self.create_future()
        try:
            done.set_result(func(*args))
        except Exception as exc:
            done.set_exception(exc)
        return done


class _Log:
    def __init__(self, clock: _Clock) -> None:
        self.clock = clock
        self.lines: list[str] = []

    def add(self, call: str, args) -> None:
        self.lines.append(f"{self.clock.ms()} {call} "
                          + json.dumps(args, sort_keys=True, separators=(",", ":"),
                                       default=_plain))


def _plain(value):
    if isinstance(value, (set, frozenset)):
        return sorted(value)
    if hasattr(value, "tolist"):
        return value.tolist()
    if callable(value):
        return value.__qualname__
    if hasattr(value, "model_dump"):
        return value.model_dump()
    raise TypeError(f"cannot log {type(value).__name__}")


class _Room:
    """The facade model: what each virtual was last told."""

    def __init__(self, log: _Log) -> None:
        self.log = log
        self.virtuals = {
            vid: {"id": vid, "active": True, "config": {},
                  "effect": {"type": "power", "config": {}}}
            for ids in CATEGORIES.values() for vid in ids}

    async def handle(self, method: str, path: str, *, json=None, **_):
        from fx import facade
        body = json if isinstance(json, dict) else {}
        self.log.add(f"facade {method} {path}", json)
        parts = path.strip("/").split("/")[1:]
        ok = facade.FacadeResponse({"status": "success"}, 200)
        if parts == ["virtuals"]:
            if method == "GET":
                return facade.FacadeResponse({"virtuals": self.virtuals}, 200)
            self.virtuals[body["id"]]["config"].update(body.get("config") or {})
            return ok
        virtual = self.virtuals.get(parts[1]) if parts[0] == "virtuals" else None
        if virtual is None:
            raise RuntimeError(f"the facade model has no {method} {path}")
        if len(parts) == 2:
            if method == "GET":
                return facade.FacadeResponse({virtual["id"]: virtual}, 200)
            virtual["active"] = bool(body.get("active", virtual["active"]))
            return ok
        if parts[2] != "effects" or method not in ("PUT", "POST"):
            raise RuntimeError(f"the facade model has no {method} {path}")
        same = virtual["effect"]["type"] == body["type"]
        config = dict(virtual["effect"]["config"]) if same else {}
        config.update(body.get("config") or {})
        virtual["effect"] = {"type": body["type"], "config": config}
        return ok


def _record_outputs(log: _Log) -> None:
    import functools
    import importlib
    for name, functions in MUTATORS.items():
        module = importlib.import_module(f"fx.{name}")
        for fn_name in sorted(functions):
            real = getattr(module, fn_name)

            def wrapped(*args, _real=real, _call=f"{name}.{fn_name}", **kwargs):
                log.add(_call, [list(args), kwargs] if args or kwargs else [])
                return _real(*args, **kwargs)

            setattr(module, fn_name, functools.wraps(real)(wrapped))


def _song(fixture: str, uri: Optional[str]) -> dict:
    data = json.loads((FIXTURES / fixture).read_text(encoding="utf-8"))
    if uri is None:
        detected = data["drop_sequences_store"]["detected"]
        return {"uri": data["uri"], "triggers": data["triggers"],
                "drops": data["drop_sequences_store"], "plan": data["plan"],
                "duration_ms": detected["duration_ms"], "genres": [],
                "room": data["room"]}
    row = data["songs"][uri]
    return {"uri": uri, "triggers": row["fired_authored"],
            "drops": row["drop_sequences"], "plan": None,
            "duration_ms": row["profile"]["duration_ms"],
            "genres": row["profile"]["artist_genre"], "room": {}}


def _color_sets() -> dict:
    """One solid set at each wheel position of his real sets (the fixtures
    hold their names and positions, not their colours)."""
    positions = json.loads(
        (FIXTURES / "drop_colour_his_sets.json").read_text(encoding="utf-8"))["sets"]
    cards = {}
    for i, row in enumerate(positions):
        if row["position_deg"] is None or row["disabled"] or row["scene_v2_opt_out"]:
            continue
        r, g, b = colorsys.hsv_to_rgb(row["position_deg"] / 360.0, 1.0, 1.0)
        card_id = f"set-{i:02d}"
        cards[card_id] = {
            "id": card_id, "name": row["name"], "kind": "set",
            "entries": [{"color_kind": "solid", "color_value":
                         f"#{round(r * 255):02x}{round(g * 255):02x}{round(b * 255):02x}"}]}
    return cards


def _write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


def _build_world(tmp: Path, song: dict, mode: str) -> dict:
    """Every store the engine reads, in the temp folder. Returns the scenes."""
    from fx import device_model, light_ownership
    from spectra import config as scfg

    storage = ROOT / "storage"
    for name, value in list(vars(scfg).items()):
        if isinstance(value, Path) and value.is_relative_to(storage):
            setattr(scfg, name, tmp / "storage" / value.relative_to(storage))
    light_ownership.OWNERSHIP_FILE = tmp / "ownership.json"
    device_model.CATEGORIES_FILE = tmp / "device_categories.json"
    _write_json(device_model.CATEGORIES_FILE, {
        name: {"id": name, "name": name, "virtuals": ids, "effects": []}
        for name, ids in CATEGORIES.items()})

    scenes = {s["id"]: s for s in json.loads(
        (FIXTURES / "pre_drop" / "his_scenes.json").read_text(encoding="utf-8"))["scenes"]}
    _write_json(scfg.SCENES_FILE, scenes)
    _write_json(scfg.SEQUENCER_FILE, {"config": {"entries": {sid: {} for sid in scenes}}})
    _write_json(scfg.COLOR_SETS_FILE, _color_sets())
    _write_json(scfg.TRIGGERS_FILE, {song["uri"]: song["triggers"]})
    _write_json(scfg.DROP_SEQUENCES_FILE, {song["uri"]: song["drops"]})

    from spectra.services import room_controls
    room = {k: v for k, v in song["room"].items()
            if k in room_controls.RoomControlState.model_fields}
    room_controls.save_room_controls(
        room_controls.load_room_controls().model_copy(
            update={**room, "scene_change_mode": mode}))
    return scenes


async def _play(song: dict, force, scenes: dict, clock: _Clock, log: _Log,
                probe: bool) -> None:
    from fx import light_ownership
    from spectra.services import engine, room_controls
    from spectra.services import trigger_engine as triggers
    from spectra.services.fx_executor import FacadeExecutor

    class LoggedExecutor(FacadeExecutor):
        def _record(self, kind, virtual_id, effect_type, params, duration_ms):
            log.add(f"exec {kind}", {"virtual_id": virtual_id,
                                     "effect_type": effect_type,
                                     "params": params, "duration_ms": duration_ms})
            super()._record(kind, virtual_id, effect_type, params, duration_ms)

    handover = light_ownership.begin_handover(light_ownership.SPECTRA)
    light_ownership.mark_quiesced(handover.token)
    light_ownership.commit(handover.token)
    engine.go_live(LoggedExecutor(clock=time.monotonic),
                   light_ownership.mint_activation_grant(light_ownership.SPECTRA))

    triggers.TICK_S = TICK_MS / 1000.0
    if probe:
        from fx import (background_fade, device_output, device_rate, device_timing,
                        hue_freeze, pulse_modulation, virtual_gain_mask)
        background_fade.set_default_s(1.0)
        device_output.flash("hues")
        device_rate.set_park_idle(False)
        device_timing.clear()
        hue_freeze.clear()
        pulse_modulation.clear()
        virtual_gain_mask.clear()

    tasks = [asyncio.create_task(c) for c in (
        engine.conductor.run(), engine._run_trigger_engine(), engine._run_pulse_feed())]
    began = clock.ns
    force_id = None
    if force is not None:
        force_id = next(sid for sid, s in scenes.items() if s["name"] == force[2])
    for at_ms in range(0, song["duration_ms"], STATE_EVERY_MS):
        await asyncio.sleep((began + at_ms * 10**6 - clock.ns) / 1e9)
        if force is not None and at_ms in force[:2]:
            before = room_controls.load_room_controls()
            after = before.model_copy(update={
                "force_scene_enabled": at_ms == force[0],
                "force_scene_scene_id": force_id})
            room_controls.save_room_controls(after)
            await room_controls.reconcile_force_scene_if_changed(before, after)
        await engine.bridge.handle_message({
            "type": "state",
            "track": {"spotify_uri": song["uri"], "progress_ms": at_ms,
                      "is_playing": True, "duration_ms": song["duration_ms"],
                      "genres": song["genres"]}})
    await asyncio.sleep((began + song["duration_ms"] * 10**6 - clock.ns) / 1e9)
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)


class _Errors(logging.Handler):
    """The engine logs and carries on when a tick or a write fails; a run that
    did that must not become an expected file."""

    def __init__(self) -> None:
        super().__init__(logging.ERROR)
        self.seen: list[str] = []

    def emit(self, record) -> None:
        self.seen.append(self.format(record))


def _child(scenario: str, out: Path, options: dict) -> None:
    guard = _Guard(str(out.parent.resolve()))
    guard.install()
    if options["read"] is not None:
        Path(options["read"]).read_bytes()
    clock = _install_clock()
    chance = _Chance()
    chance.install()
    sys.path.insert(0, str(ROOT))
    if options["stir"]:
        random.random(), random.Random(), uuid.uuid4(), secrets.token_hex()
    errors = _Errors()
    logging.getLogger().addHandler(errors)
    _title, fixture, uri, mode, force = SCENARIOS[scenario]
    song = _song(fixture, uri)
    if options["shift"] is not None:
        index, ms = options["shift"]
        row = song["triggers"][index]
        row["trigger_offset_ms"] = row.get("trigger_offset_ms", 0) + ms

    log = _Log(clock)
    if options["draws"]:
        chance.note = lambda kind, detail: log.add(f"chance.{kind}", detail)
    scenes = _build_world(out.parent, song, mode)

    from fx import facade
    from spectra.services import analysed_flares, midsong_generator
    from spectra.services.trigger_engine import trigger_engine

    room = _Room(log)
    facade.handle = room.handle
    facade._host = room
    _record_outputs(log)

    # The fixtures hold the plan this song's analysis produced; the analysis
    # files themselves are not in the repository.
    if song["plan"] is not None:
        plan = analysed_flares.SongPlan(
            [midsong_generator.CandidateMoment(**m) for m in song["plan"]["scene_cues"]],
            [analysed_flares.FlareMoment(**m) for m in song["plan"]["flares"]],
            song["plan"]["rank_of"])
        trigger_engine._analysed_plan = lambda u, stored: plan
    # Parsing the trigger file on every 10 ms poll would dominate the run.
    stored = trigger_engine._list_triggers(song["uri"])
    trigger_engine._list_triggers = lambda u: list(stored) if u == song["uri"] else []

    loop = _Loop(clock)
    asyncio.set_event_loop(loop)
    chance.reseed()
    if options["probe"]:
        log.add("chance.first_draws", _first_draws())
    loop.run_until_complete(_play(song, force, scenes, clock, log, options["probe"]))
    if errors.seen:
        raise SystemExit("the engine logged errors:\n" + "\n".join(errors.seen[:5]))
    if guard.strayed:
        raise SystemExit("the engine run touched files it may not:\n"
                         + "\n".join(sorted(guard.strayed)))
    out.write_text("\n".join(log.lines) + "\n", encoding="utf-8")


def draws_up_to_write(log: str, writes: int = 2) -> str:
    """The head of a `draws` log: everything up to its nth facade or exec line."""
    seen, head = 0, []
    for line in log.splitlines():
        head.append(line)
        seen += line.split(" ", 2)[1] in ("facade", "exec")
        if seen == writes:
            break
    return "\n".join(head)


if __name__ == "__main__":
    if sys.argv[1:2] == ["--draws"]:
        print(draws_up_to_write(run(sys.argv[2], draws=True)))
    elif sys.argv[1:] == ["--update"]:
        EXPECTED.mkdir(exist_ok=True)
        for name, log in run_all({n: {"scenario": n} for n in SCENARIOS}).items():
            (EXPECTED / f"{name}.log").write_text(log, encoding="utf-8")
            print(f"{name}: {len(log.splitlines())} lines")
    else:
        _child(sys.argv[1], Path(sys.argv[2]), json.loads(sys.argv[3]))
