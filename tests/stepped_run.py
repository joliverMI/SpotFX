"""Whole scenes on virtual lights in stepped mode (fx/stepped.py), recorded as
a hash of every frame of every light group and of every packet each device
would be sent.

    python tests/stepped_run.py                  check every scene (the sweep)
    python tests/stepped_run.py --scenes fish    check some
    python tests/stepped_run.py --update         record again, after a change
                                                 that is meant to change what
                                                 the lights show

One run is one scene, one energy level and one frame rate: 60 seconds of the
recorded song in tests/fixtures/stepped/, through TIMELINE, with the
production engine wiring and the real effects. Records are in
tests/fixtures/stepped/records/, one file a scene; the frames themselves are
written to the temp folder ($SPECTRA_STEPPED_FRAMES, else
<temp>/spectra-stepped-frames-<user>), one .npz a run. The gate keeps its own
in pytest's temp folder.

A record is a header line of JSON, holding a SHA-256 of each stream of each
run, followed by the first two bytes of the SHA-256 of every frame, gzipped.
The full digest decides pass or fail; the two bytes say which frame differed.

Streams:
  light:<virtual>  the 8-bit picture of one light group. On the crystal only
                   the real cells of the rectangle count.
  wire:<device>    every packet sent to one device during that frame: DDP to
                   a strip, the Hue stream payload before encryption to a
                   bridge.

A record holds for one C library version and one aubio-ledfx version: the
first rounds the maths, the second decides what the effects hear, and either
can give another picture. made-with.txt names both, and the checks run these
records on them.

The crystal is capped at 30 frames a second in the room and most effects were
tuned at 60, so every scene is recorded at both (FPS).
"""
from __future__ import annotations

import argparse
import asyncio
import concurrent.futures
import getpass
import gzip
import hashlib
import importlib.metadata
import json
import logging
import os
import platform
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Optional

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS))

import engine_run  # noqa: E402 -- puts the repository root on the path
from engine_run import FIXTURES, ROOT  # noqa: E402
from fx.stepped import Chance, StepLoop, Threadless, Wire, install_clock  # noqa: E402

SONG = FIXTURES / "stepped" / "ascend_0-61s.flac"
RECORDS = FIXTURES / "stepped" / "records"
FPS = (30, 60)
ENERGIES = (0.2, 0.55, 0.9)
SECONDS = 60
#: (ms into the run, trigger action). The song is quiet until 28 s and loud
#: from there, which is where the drop lands.
TIMELINE = (
    (500, "fire_scene"), (8_000, "flare"), (16_000, "charge"),
    (24_000, "lull"), (28_000, "drop"), (40_000, "flare"), (50_000, "flare"),
)
TAG = 2

#: record name -> scene name. The music scenes are those with a scene skill
#: in .claude/skills/.
SCENES = {
    "black-hole-v2": "Black Hole V2",
    "black-hole-v2-ui": "Black Hole V2 UI",
    "dancers-v2": "Dancers V2",
    "eye-v2": "Eye V2",
    "fireworks-v2": "Fireworks V2",
    "fish": "Fish",
    "orbits-v2": "Orbits V2",
    "pacman-v2": "Pacman V2",
    "sauron": "Sauron",
    "squiggles-v2": "Squiggles V2",
    "star": "STAR",
    "house-star": "House Star",
    "house-fish": "House Fish",
    "holiday-twinkle": "Holiday Twinkle",
    "holiday-chase": "Holiday Chase",
}
#: in the gate every run: Star reads a strip's picture, Fish has its own
#: strip effect and flares, House Fish has the effect that had its own thread
GATE = ("star", "fish", "house-fish")

CATEGORIES = {
    "Matrix": ["crystal-mapper"],
    # Black Hole V2 UI names this category; its lights are not in the
    # repository, so it is modelled as the crystal
    "Particles": ["crystal-mapper"],
    "Strips": ["tv-mapper", "radial-dummy"],
    "Singles": ["hues", "single-color-effect"],
}
#: render order: Star reads radial-dummy's picture, so that goes first
VIRTUALS = ("radial-dummy", "tv-mapper", "crystal-mapper", "hues",
            "single-color-effect", "holiday-strip")
HOLIDAY_STRIP_PIXELS = 100
WIRE_KINDS = {"wled": "ddp", "hue": "hue"}


def frames_root() -> Path:
    # named for the user: the first one to make a folder in a shared temp
    # folder owns it, and nobody else can write there
    return Path(os.environ.get("SPECTRA_STEPPED_FRAMES")
                or Path(tempfile.gettempdir())
                / f"spectra-stepped-frames-{getpass.getuser()}")


def run_name(energy: float, fps: int) -> str:
    return f"energy{round(energy * 100):02d}_fps{fps}"


def child_env(tmp: str, hash_seed: str = "0") -> dict:
    """The environment a run's interpreter starts with: no inherited
    settings, its storage in `tmp`, and numpy held to baseline processor
    features."""
    # numpy and its OpenBLAS pick code by processor, and the paths round
    # differently; a fish's course amplifies that into another picture.
    # Both read these only while they are first imported.
    from numpy._core._multiarray_umath import __cpu_dispatch__
    return {"PATH": "/usr/bin:/bin", "HOME": tmp, "PYTHONHASHSEED": hash_seed,
            "TZ": "UTC", "LANG": "C.UTF-8", "OMP_NUM_THREADS": "1",
            "OPENBLAS_NUM_THREADS": "1",
            "OPENBLAS_CORETYPE": "Nehalem",
            "NPY_DISABLE_CPU_FEATURES": " ".join(__cpu_dispatch__),
            "SPECTRA_STORAGE_DIR": str(Path(tmp) / "spectra")}


def run(scene: str, energy: float, fps: int, *, seconds: int = SECONDS,
        hash_seed: str = "0", default: Optional[list] = None,
        reach_out: Optional[str] = None, frames: Optional[Path] = None,
        python: str = sys.executable) -> dict:
    """{stream: [the SHA-256 of each frame]} of one run, in its own
    interpreter. `default` = [effect, key, value] changes that effect's schema
    default; `reach_out` ("socket" or "sound") makes the run try to open one,
    to show the guard refusing it. `frames` is the folder for the frames: runs
    of one scene side by side need one each."""
    with tempfile.TemporaryDirectory(prefix="stepped-run-") as tmp:
        out = Path(tmp) / "hashes.json"
        frames = frames or frames_root() / scene
        frames.mkdir(parents=True, exist_ok=True)
        env = child_env(tmp, hash_seed)
        options = {"scene": scene, "energy": energy, "fps": fps,
                   "seconds": seconds, "default": default,
                   "reach_out": reach_out,
                   "frames": str(frames / f"{run_name(energy, fps)}.npz")}
        done = subprocess.run(
            [python, str(Path(__file__).resolve()), "--child", str(out),
             json.dumps(options)],
            env=env, cwd=tmp, capture_output=True, text=True, timeout=900)
        if done.returncode != 0:
            raise AssertionError(f"stepped run {scene} {run_name(energy, fps)} "
                                 f"failed:\n{done.stderr[-4000:]}")
        return json.loads(out.read_text(encoding="utf-8"))


def digest(frames: list[str]) -> str:
    return hashlib.sha256(bytes.fromhex("".join(frames))).hexdigest()


def tags(frames: list[str]) -> bytes:
    return b"".join(bytes.fromhex(f)[:TAG] for f in frames)


def pack(runs: dict[str, dict]) -> bytes:
    """{run name: {stream: [frame hashes]}} as a record file."""
    header, body = {}, []
    for name, streams in sorted(runs.items()):
        header[name] = {stream: [len(frames), digest(frames)]
                        for stream, frames in streams.items()}
        body.extend(tags(frames) for frames in streams.values())
    text = json.dumps(header, separators=(",", ":")).encode() + b"\n"
    return gzip.compress(text + b"".join(body), 9, mtime=0)


def unpack(data: bytes) -> dict[str, dict]:
    """A record file as {run name: {stream: (digest, tags)}}."""
    raw = gzip.decompress(data)
    text, body = raw.split(b"\n", 1)
    out, at = {}, 0
    for name, streams in json.loads(text).items():
        out[name] = {}
        for stream, (count, full) in streams.items():
            out[name][stream] = (full, body[at:at + count * TAG])
            at += count * TAG
    return out


def difference(scene: str, energy: float, fps: int,
               streams: dict[str, list[str]], record: dict) -> Optional[str]:
    """None when the run matches its record; otherwise the scene, the light
    group and the first frame that differs."""
    name = run_name(energy, fps)
    where = f"{SCENES[scene]} at energy {energy}, {fps} fps"
    expected = record.get(name)
    if expected is None:
        return f"{where}: no record"
    if set(expected) != set(streams):
        return (f"{where}: the record holds {sorted(expected)}, "
                f"the run {sorted(streams)}")
    first = None
    for order, (stream, frames) in enumerate(streams.items()):
        full, was = expected[stream]
        if digest(frames) == full:
            continue
        now = tags(frames)
        frame = next((i for i in range(min(len(was), len(now)) // TAG)
                      if was[i * TAG:(i + 1) * TAG] != now[i * TAG:(i + 1) * TAG]),
                     min(len(was), len(now)) // TAG)
        if first is None or (frame, order) < first[:2]:
            first = (frame, order, stream)
    if first is None:
        return None
    frame, _, stream = first
    kind, light = stream.split(":", 1)
    what = f"light group {light}" if kind == "light" else f"packets to {light}"
    return (f"{where}: {what} differs first at frame {frame} "
            f"({frame / fps:.2f} s)")


def record_path(scene: str) -> Path:
    return RECORDS / f"{scene}.bin"


def made_with_path() -> Path:
    return RECORDS / "made-with.txt"


def made_with() -> str:
    """The libraries the records' pictures depend on."""
    import numpy
    return (f"numpy {numpy.__version__}, {' '.join(platform.libc_ver())}, "
            f"aubio-ledfx {importlib.metadata.version('aubio-ledfx')}")


def platform_note() -> str:
    """Empty when this run has the libraries the records were made with.
    Others may draw differently, so a difference need not be the code's."""
    recorded = made_with_path().read_text(encoding="utf-8").strip()
    if recorded == made_with():
        return ""
    return (f"the records were made with {recorded}; "
            f"this run used {made_with()}")


def check(scenes, *, update: bool = False, workers: Optional[int] = None) -> list[str]:
    """Run every energy and frame rate of `scenes` side by side; returns what
    differs from the records, or writes them."""
    workers = workers or min(4, os.cpu_count() or 1)
    keys = [(s, e, f) for s in scenes for e in ENERGIES for f in FPS]
    with concurrent.futures.ThreadPoolExecutor(workers) as pool:
        results = dict(zip(keys, pool.map(lambda k: run(*k), keys)))
    problems = []
    for scene in scenes:
        mine = {(e, f): results[s, e, f] for s, e, f in keys if s == scene}
        if update:
            RECORDS.mkdir(parents=True, exist_ok=True)
            made_with_path().write_text(made_with() + "\n", encoding="utf-8")
            record_path(scene).write_bytes(pack(
                {run_name(e, f): streams for (e, f), streams in mine.items()}))
            continue
        if not record_path(scene).exists():
            problems.append(f"{SCENES[scene]}: no record")
            continue
        record = unpack(record_path(scene).read_bytes())
        for (energy, fps), streams in mine.items():
            found = difference(scene, energy, fps, streams, record)
            if found:
                problems.append(found)
    if problems and platform_note():
        problems.append(platform_note())
    return problems


# ── everything below runs in the child interpreter ──────────────────────────

class _Guard(engine_run._Guard):
    """The write record's guard, which refuses every connection, datagram and
    child process, plus the files a scene run reads and the sound library."""

    DATA = engine_run._Guard.DATA | {
        "storage/device_profiles/crystal-mapper.json",
        str(SONG.relative_to(ROOT)),
    }

    def __init__(self, tmp: str, frames: str) -> None:
        super().__init__(tmp)
        self.own = (*self.own, frames, str(ROOT / "fx" / "assets_builtin"))

    def install(self) -> None:
        # importing sounddevice starts PortAudio, which opens the sound server
        sys.modules["sounddevice"] = None
        super().install()


def _room() -> dict:
    """The shape of the room, from the test that owns it, plus the holiday
    strip."""
    from test_preview_layout import ROOM
    devices = {d["id"]: d for d in ROOM["devices"]}
    devices["holiday-strip"] = {"id": "holiday-strip", "type": "wled",
                                "config": {"name": "holiday-strip",
                                           "pixel_count": HOLIDAY_STRIP_PIXELS}}
    virtuals = {v["id"]: v for v in ROOM["virtuals"]}
    virtuals["holiday-strip"] = {
        "id": "holiday-strip", "config": {"name": "holiday-strip", "mapping": "span", "rows": 1},
        "segments": [["holiday-strip", 0, HOLIDAY_STRIP_PIXELS - 1, False]]}
    virtuals = [virtuals[vid] for vid in VIRTUALS]
    used = {seg[0] for v in virtuals for seg in v["segments"]}
    return {"devices": [devices[d] for d in sorted(used)], "virtuals": virtuals}


def _write_fx_config(config_dir: Path, room: dict, fps: int) -> None:
    """Every device a dummy, so the host needs no ownership of real lights;
    Wire stands in for the drivers."""
    from fx.consts import CONFIGURATION_VERSION
    virtuals = [{
        "id": v["id"], "auto_generated": False, "is_device": None,
        "config": {k: v["config"][k] for k in ("name", "mapping", "rows")},
        "segments": [seg[:4] + seg[4:5] for seg in v["segments"]],
        "effect": {"type": "singleColor", "config": {"color": "#000000"}},
    } for v in room["virtuals"]]
    devices = [{"id": d["id"], "type": "dummy",
                "config": {"name": d["id"], "refresh_rate": fps,
                           "pixel_count": d["config"]["pixel_count"]}}
               for d in room["devices"]]
    config_dir.mkdir(parents=True, exist_ok=True)
    (config_dir / "config.json").write_text(json.dumps({
        "configuration_version": CONFIGURATION_VERSION,
        "devices": devices, "virtuals": virtuals}), encoding="utf-8")


def _timeline(scene_id: str, energy: float) -> list[dict]:
    rows = []
    for i, (at_ms, kind) in enumerate(TIMELINE):
        action = ({"kind": "fire_scene", "scene_id": scene_id}
                  if kind == "fire_scene" else
                  {"kind": "fire_response", "event_class": kind})
        rows.append({"id": f"step-{i}", "timestamp_ms": at_ms,
                     "action": {**action, "intensity": energy}})
    return rows


def _all_scenes() -> dict:
    from scripts.seed_holiday_effect_scenes import scene_entries
    scenes = engine_run._scenes()
    scenes.update(scene_entries(scenes))
    # several were switched off the day they were read; a record needs each
    return {sid: {**s, "disabled": False} for sid, s in scenes.items()}


def baseline_numpy() -> None:
    """Stop the run unless child_env held numpy to baseline features."""
    from numpy._core._multiarray_umath import __cpu_dispatch__, __cpu_features__
    wider = [f for f in __cpu_dispatch__ if __cpu_features__.get(f)]
    if wider:
        raise SystemExit(f"numpy is still using processor features {wider}")


def _change_default(effect_type: str, key: str, value) -> None:
    import voluptuous as vol
    from fx import device_model
    schema = device_model._effect_class(effect_type).schema().schema
    marker = next(k for k in schema if str(k) == key)
    marker.default = vol.default_factory(value)


class Room:
    """The stepped room, live: every light group on virtual lights, Wire in
    place of each driver, Spectra holding the room with the production
    engine wiring. `record()` keeps one frame of every stream."""

    def __init__(self, host, source, wires: dict, virtuals: list, real) -> None:
        self.host, self.source, self.wires = host, source, wires
        self.virtuals, self.real = virtuals, real
        self.streams = {f"light:{v.id}": [] for v in virtuals}
        self.streams.update({f"wire:{did}": [] for did in wires})
        self.pictures = {v.id: [] for v in virtuals}

    @classmethod
    async def open(cls, tmp: str, room: dict, fps: int, rate: int, clock) -> "Room":
        from fx import facade, light_ownership
        from fx.audio_ingest import HubMelbankSource
        from fx.effects import audio as fx_audio
        from fx.host import FxHost
        from spectra.services import engine
        from spectra.services.fx_executor import FacadeExecutor
        from spectra.services.preview_stream import profile_cell_index

        fx_audio.AudioAnalysisSource = HubMelbankSource
        _write_fx_config(Path(tmp) / "fx", room, fps)
        host = FxHost(str(Path(tmp) / "fx"))
        source = host.audio = HubMelbankSource(host, input_rate=rate)
        await host.start()
        host.audio = source
        facade.set_host(host)

        wires = {}
        for d in room["devices"]:
            if d["type"] in WIRE_KINDS:
                wires[d["id"]] = Wire(WIRE_KINDS[d["type"]])
                host.devices.get(d["id"]).flush = wires[d["id"]].flush
        virtuals = [host.virtuals.get(v["id"]) for v in room["virtuals"]]
        missing = [v["id"] for v, built in zip(room["virtuals"], virtuals)
                   if built is None or not built.active]
        if missing:
            raise SystemExit(f"virtual lights did not come up: {missing}")
        real = profile_cell_index("crystal-mapper", 2664, 37)

        handover = light_ownership.begin_handover(light_ownership.SPECTRA)
        light_ownership.mark_quiesced(handover.token)
        light_ownership.commit(handover.token)
        engine.go_live(FacadeExecutor(clock=clock.seconds),
                       light_ownership.mint_activation_grant(light_ownership.SPECTRA))
        return cls(host, source, wires, virtuals, real)

    def record(self) -> None:
        import numpy as np
        for v in self.virtuals:
            frame = v.assembled_frame if v.active else None
            shown = np.zeros((0, 3), np.uint8) if frame is None else np.asarray(frame).astype(np.uint8)
            if v.id == "crystal-mapper" and frame is not None:
                shown = shown[self.real]
            self.streams[f"light:{v.id}"].append(hashlib.sha256(shown.tobytes()).hexdigest())
            self.pictures[v.id].append(shown.copy())
        for did, wire in self.wires.items():
            sent = b"".join(len(p).to_bytes(4, "big") + p for p in wire.take())
            self.streams[f"wire:{did}"].append(hashlib.sha256(sent).hexdigest())

    def save_pictures(self, path: str) -> None:
        import numpy as np
        np.savez_compressed(path, **{
            vid: np.stack(seen) for vid, seen in self.pictures.items()
            if len({f.shape for f in seen}) == 1})


async def _play(options: dict, song: dict, room: dict, clock, stepped) -> dict:
    import soundfile

    from spectra.services import engine
    from spectra.services import trigger_engine as triggers

    fps, seconds = options["fps"], options["seconds"]
    pcm, rate = soundfile.read(SONG, dtype="float32")
    lit = await Room.open(options["tmp"], room, fps, rate, clock)
    triggers.TICK_S = engine_run.TICK_MS / 1000.0

    tasks = [asyncio.create_task(c) for c in (
        engine.conductor.run(), engine._run_trigger_engine(), engine._run_pulse_feed())]
    began = clock.ns
    for n in range(seconds * fps):
        if n % fps == 0:
            await engine.bridge.handle_message({
                "type": "state",
                "track": {"spotify_uri": song["uri"], "progress_ms": n * 1000 // fps,
                          "is_playing": True, "duration_ms": song["duration_ms"],
                          "genres": []}})
        await asyncio.sleep((began + (n + 1) * 10**9 // fps - clock.ns) / 1e9)
        lit.source.ingest(pcm[n * rate // fps:(n + 1) * rate // fps])
        stepped.step(lit.virtuals)
        lit.record()
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
    lit.save_pictures(options["frames"])
    return lit.streams


def _child(out: Path, options: dict) -> None:
    guard = _Guard(str(out.parent.resolve()), str(Path(options["frames"]).parent))
    guard.install()
    clock = install_clock()
    chance = Chance()
    chance.install()
    if options["reach_out"] == "socket":
        import socket
        socket.socket(socket.AF_INET, socket.SOCK_DGRAM).sendto(b"x", ("127.0.0.1", 9))
    if options["reach_out"] == "sound":
        import sounddevice  # noqa: F401
    baseline_numpy()
    errors = engine_run._Errors()
    logging.getLogger().addHandler(errors)

    scenes = _all_scenes()
    scene_id = next(sid for sid, s in scenes.items() if s["name"] == SCENES[options["scene"]])
    song = {"uri": "spotify:track:stepped", "drops": {}, "room": {},
            "duration_ms": options["seconds"] * 1000,
            "triggers": _timeline(scene_id, options["energy"])}
    engine_run._build_world(out.parent, song, "full", scenes=scenes, categories=CATEGORIES)
    options["tmp"] = str(out.parent)
    room = _room()

    from spectra.services import engine  # noqa: F401 -- imported before reseeding
    from fx.host import FxHost  # noqa: F401

    stepped = Threadless(clock)
    stepped.install()
    if options["default"]:
        _change_default(*options["default"])
    loop = StepLoop(clock)
    asyncio.set_event_loop(loop)
    chance.reseed()
    streams = loop.run_until_complete(_play(options, song, room, clock, stepped))
    if errors.seen:
        raise SystemExit("the run logged errors:\n" + "\n".join(errors.seen[:5]))
    if guard.strayed:
        raise SystemExit("the run touched files it may not:\n"
                         + "\n".join(sorted(guard.strayed)))
    out.write_text(json.dumps(streams), encoding="utf-8")


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--scenes", nargs="+", choices=SCENES, default=list(SCENES))
    ap.add_argument("--update", action="store_true")
    ap.add_argument("--workers", type=int)
    args = ap.parse_args(argv)
    problems = check(args.scenes, update=args.update, workers=args.workers)
    for line in problems:
        print(line)
    done = f"{len(args.scenes) * len(ENERGIES) * len(FPS)} runs"
    print(f"{done} recorded" if args.update else
          f"{done}: {len(problems)} differ" if problems else f"{done}: 0 differ")
    return 1 if problems else 0


if __name__ == "__main__":
    if sys.argv[1:2] == ["--child"]:
        _child(Path(sys.argv[2]), json.loads(sys.argv[3]))
    else:
        sys.exit(main(sys.argv[1:]))
