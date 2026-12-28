"""A house look replayed against today's house scene fire, on virtual lights in
stepped mode (fx/stepped.py), frame by frame.

    python tests/house_look_run.py      compare every look the check names

Each comparison is two runs of the stepped room (tests/stepped_run.py), each
in its own interpreter, the same up to one moment, FIRE_AT_MS:

  fire  house lighting fires the scene the way it does today:
        house._apply_scene_and_colour with a mode whose pools hold the one
        scene and the one colour card, at the mode's energy and press glide
        (scene_sequencer.fire_scene_by_id, origin="house")
  look  the look export builds its looks (spectra.services.house_looks:
        the pools' with refresh(), or one on request with build_look()), the
        engine keeps them (KeepLooks), and the look is read back from the
        engine (GetLooks), through JSON, and shown with its SetEffects at the
        same glide

Both hear the same song, with no music state: nothing tells the engine a song
is playing, and no conductor, trigger clock or pulse feed runs, so each run
shows the fire's own writes and nothing re-worked after it (what the
engine re-works after a fire is listed in docs/agents/engine-port.md, "House
looks"). A run's streams are a SHA-256 of every frame of every light group
and of the packets each device was sent (tests/stepped_run.py, "Streams").
A comparison passes when every frame of every stream is the same.

A group card picks its member at the fire; the fire run reports the member it
picked and the look run shows that member's look.
"""
from __future__ import annotations

import argparse
import asyncio
import concurrent.futures
import json
import logging
import os
import subprocess
import sys
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Optional

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS))

import engine_run  # noqa: E402 -- puts the repository root on the path
import house_world  # noqa: E402
import stepped_run  # noqa: E402
from fx.stepped import Chance, StepLoop, Threadless, install_clock  # noqa: E402

FPS = 30
SECONDS = 8
#: when both runs show the scene: the room has run on its start effect first
FIRE_AT_MS = 500


@dataclass(frozen=True)
class Case:
    """One comparison: a scene in a colour card, as house lighting reaches
    it. `mode` is the house mode whose pools hold them, `season` the season
    laid over it (None for the mode as he authored it); with no mode, the
    look is built on request at `energy`."""
    scene: str
    color_set: str
    mode: Optional[str] = None
    season: Optional[str] = None
    energy: Optional[float] = None

    @property
    def name(self) -> str:
        where = (f"{self.mode} with {self.season}" if self.season else self.mode) \
            if self.mode else f"on request at energy {self.energy}"
        return f"{self.scene} in {self.color_set} ({where})"


#: Both house scenes and both holiday scenes, three colour cards each: a
#: group with palette sync, a group of copies and sets named by their own id,
#: from the modes and the seasons that hold them; and one look on request for
#: a scene in no pool, at an energy no mode uses.
CASES = (
    Case("House Star", "Calm", "Standard"),
    Case("House Star", "Calm - Evening", "Evening"),
    Case("House Star", "Winter Frost", "Standard", "Winter"),
    Case("House Fish", "Night Light", "Dim"),
    Case("House Fish", "Christmas", "Dim", "Christmas"),
    Case("House Fish", "Halloween", "Dim", "Halloween"),
    Case("Holiday Twinkle", "Night Light", "Night light"),
    Case("Holiday Twinkle", "Christmas", "Dim", "Christmas"),
    Case("Holiday Twinkle", "Hanukkah", "Dim", "Hanukkah"),
    Case("Holiday Chase", "Night Light", "Dim"),
    Case("Holiday Chase", "Valentine's", "Dim", "Valentine's"),
    Case("Holiday Chase", "New Year's Eve", "Dim", "New Year's Eve"),
    Case("Black Hole V2", "Calm - Green", energy=0.7),
)


def run(case: Case, arm: str, *, member: Optional[str] = None,
        break_look: Optional[str] = None, python: str = sys.executable) -> dict:
    """One run, in its own interpreter: {"streams": {stream: [frame
    SHA-256]}, "member": the member a group card wore, "lit": the streams
    whose last frame is not dark}. `arm` is "fire" or "look"; a look run
    of a group card shows `member`'s look. `break_look` names a change the
    look run makes to the look before showing it, to see the check fail."""
    with tempfile.TemporaryDirectory(prefix="house-look-run-") as tmp:
        out = Path(tmp) / "result.json"
        frames = Path(tmp) / "frames"
        frames.mkdir()
        options = {"case": asdict(case), "arm": arm, "member": member,
                   "break_look": break_look,
                   "frames": str(frames / "frames.npz")}
        done = subprocess.run(
            [python, str(Path(__file__).resolve()), "--child", str(out),
             json.dumps(options)],
            env=stepped_run.child_env(tmp), cwd=tmp, capture_output=True,
            text=True, timeout=600)
        if done.returncode != 0:
            raise AssertionError(f"{arm} run of {case.name} failed:\n"
                                 f"{done.stderr[-4000:]}")
        return json.loads(out.read_text(encoding="utf-8"))


def first_difference(fire: dict, look: dict) -> Optional[str]:
    """None when every frame of every stream is the same; otherwise the
    first frame that differs and where."""
    if set(fire) != set(look):
        return f"the fire has streams {sorted(fire)}, the look {sorted(look)}"
    first = None
    for stream in fire:
        a, b = fire[stream], look[stream]
        frame = next((i for i, (x, y) in enumerate(zip(a, b)) if x != y),
                     None if len(a) == len(b) else min(len(a), len(b)))
        if frame is not None and (first is None or frame < first[0]):
            first = (frame, stream)
    if first is None:
        return None
    frame, stream = first
    return f"{stream} differs first at frame {frame} ({frame / FPS:.2f} s)"


def differing_frames(fire: dict, look: dict) -> int:
    """How many frames differ in at least one stream."""
    count = max(len(s) for s in (*fire.values(), *look.values()))
    return sum(1 for i in range(count)
               if any(fire.get(k, [])[i:i + 1] != look.get(k, [])[i:i + 1]
                      for k in set(fire) | set(look)))


def compare(case: Case, *, break_look: Optional[str] = None) -> dict:
    """Run the fire, then the look of the member it wore; what differs."""
    fire = run(case, "fire")
    look = run(case, "look", member=fire["member"], break_look=break_look)
    return {"case": case.name, "member": fire["member"],
            "frames": len(next(iter(fire["streams"].values()))),
            "differing": differing_frames(fire["streams"], look["streams"]),
            "first": first_difference(fire["streams"], look["streams"]),
            "lit": fire["lit"], "look": look["look"]}


def compare_all(cases=CASES, *, break_look: Optional[str] = None,
                workers: Optional[int] = None) -> list[dict]:
    workers = workers or min(4, os.cpu_count() or 1)
    with concurrent.futures.ThreadPoolExecutor(workers) as pool:
        return list(pool.map(lambda case: compare(case, break_look=break_look),
                             cases))


# ── everything below runs in the child interpreter ──────────────────────────

def _mode(case: Case):
    """The house mode as house.current_mode() would give it (with the
    season laid over it), narrowed to the case's scene and colour card; or,
    on request, a mode of just those at the case's energy."""
    from spectra.models.house_mode import ColorPick, HouseFlow, HouseMode, ScenePick
    from spectra.services import color_sets, house_store, scene_store, seasons, seasons_store
    scene = next(s for s in scene_store.list_all() if s.name == case.scene)
    card = next(c for c in color_sets.list_all() if c.name == case.color_set)
    if case.mode is None:
        mode = HouseMode(name="On request", flow=HouseFlow(intensity=case.energy))
    else:
        mode = house_store.find_mode(case.mode)
        if case.season is not None:
            season = seasons_store.find_season(case.season)
            mode = seasons.build_overlay(mode, season.overlay_for(mode.name))
        if not any(p.scene_id == scene.id for p in mode.scenes):
            raise SystemExit(f"{case.mode} does not hold {case.scene}")
        if not any(p.card_id == card.id for p in mode.color_sets):
            raise SystemExit(f"{case.name}: the mode's colour pool does not hold it")
    return mode.model_copy(update={"scenes": [ScenePick(scene_id=scene.id)],
                                   "color_sets": [ColorPick(card_id=card.id)]})


async def _fire(case: Case, mode, worn: dict) -> None:
    from spectra.services import color_set_groups, house
    real = color_set_groups.resolve_group_member

    def recording(card, member_id):
        worn["member"] = member_id
        return real(card, member_id)

    color_set_groups.resolve_group_member = recording
    done = await house._apply_scene_and_colour(
        mode, mode.transitions.button_glide_s, refire=True, prefer_remembered=False)
    if done.get("scene_fired") != case.scene or done["problems"]:
        raise SystemExit(f"the house did not fire {case.name}: {done}")


def _broken(look, how: str):
    """The look with one deliberate fault, to see the comparison catch it."""
    from spectra.engine_port import messages as m
    if how == "first-write-dimmer":
        first, *rest = look.writes
        config = {**first.config, "brightness": 0.5}
        writes = [m.GroupWrite(first.group, first.effect_type, config), *rest]
    elif how == "drop-last-write":
        writes = list(look.writes[:-1])
    else:
        raise SystemExit(f"no such fault {how!r}")
    return m.Look.from_dict({**look.to_dict(), "writes": [w.to_dict() for w in writes]})


async def _show_look(case: Case, mode, options: dict) -> dict:
    from spectra.engine_port import light_engine
    from spectra.engine_port import messages as m
    from spectra.services import color_sets, house_looks, scene_store
    scene = next(s for s in scene_store.list_all() if s.name == case.scene)
    card = next(c for c in color_sets.list_all() if c.name == case.color_set)
    member = options["member"] if card.kind == "group" else None
    if case.mode is None:
        await house_looks.build_look(scene.id, card.id, case.energy, member)
    else:
        await house_looks.refresh()
    key = m.look_key(scene.id, card.id, mode.flow.intensity, member)
    held = await light_engine().get_looks(m.GetLooks(keys=[key]))
    if [lk.key for lk in held.looks] != [key]:
        raise SystemExit(f"the engine does not hold the look {key}")
    look = m.decode(m.encode(held)).looks[0]
    if options["break_look"]:
        look = _broken(look, options["break_look"])
    glide_ms = int(mode.transitions.button_glide_s * 1000)
    reply = await light_engine().set_effects(look.set_effects(transition_ms=glide_ms))
    if not reply.ok:
        raise SystemExit(f"the engine refused the look: {reply.refusal}")
    return look.to_dict()


async def _play(options: dict, room: dict, clock, stepped) -> dict:
    import numpy as np
    import soundfile
    case = Case(**options["case"])
    pcm, rate = soundfile.read(stepped_run.SONG, dtype="float32")
    lit = await stepped_run.Room.open(options["tmp"], room, FPS, rate, clock)
    mode = _mode(case)
    worn: dict = {"member": None}
    look = None
    began = clock.ns
    for n in range(SECONDS * FPS):
        if n == FIRE_AT_MS * FPS // 1000:
            if options["arm"] == "fire":
                await _fire(case, mode, worn)
            else:
                look = await _show_look(case, mode, options)
        await asyncio.sleep((began + (n + 1) * 10**9 // FPS - clock.ns) / 1e9)
        lit.source.ingest(pcm[n * rate // FPS:(n + 1) * rate // FPS])
        stepped.step(lit.virtuals)
        lit.record()
    lit.save_pictures(options["frames"])
    shown = {f"light:{vid}": bool(np.any(seen[-1])) for vid, seen in lit.pictures.items()}
    return {"streams": lit.streams, "member": worn["member"],
            "lit": sorted(k for k, on in shown.items() if on), "look": look}


def _child(out: Path, options: dict) -> None:
    guard = stepped_run._Guard(str(out.parent.resolve()), str(Path(options["frames"]).parent))
    guard.install()
    clock = install_clock()
    chance = Chance()
    chance.install()
    stepped_run.baseline_numpy()
    errors = engine_run._Errors()
    logging.getLogger().addHandler(errors)

    song = {"uri": "spotify:track:stepped", "drops": {}, "room": {},
            "duration_ms": SECONDS * 1000, "triggers": []}
    scenes = house_world.scenes()
    engine_run._build_world(out.parent, song, "full", scenes=scenes,
                            categories=house_world.CATEGORIES)
    from fx import device_model
    from spectra import config as scfg
    house_world.write(scfg.SCENES_FILE, scfg.COLOR_SETS_FILE, scfg.HOUSE_MODES_FILE,
                      scfg.SEASONS_FILE, device_model.CATEGORIES_FILE)
    options["tmp"] = str(out.parent)
    room = stepped_run._room()

    from spectra.services import engine  # noqa: F401 -- imported before reseeding
    from fx.host import FxHost  # noqa: F401

    stepped = Threadless(clock)
    stepped.install()
    loop = StepLoop(clock)
    asyncio.set_event_loop(loop)
    chance.reseed()
    result = loop.run_until_complete(_play(options, room, clock, stepped))
    if errors.seen:
        raise SystemExit("the run logged errors:\n" + "\n".join(errors.seen[:5]))
    if guard.strayed:
        raise SystemExit("the run touched files it may not:\n"
                         + "\n".join(sorted(guard.strayed)))
    out.write_text(json.dumps(result), encoding="utf-8")


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--workers", type=int)
    ap.add_argument("--break-look", choices=("first-write-dimmer", "drop-last-write"),
                    help="show each look with this fault, to see the check catch it")
    ap.add_argument("--json", help="write every comparison to this file")
    args = ap.parse_args(argv)
    results = compare_all(break_look=args.break_look, workers=args.workers)
    for r in results:
        print(f"{r['case']}: {r['differing']} of {r['frames']} frames differ"
              + (f"; {r['first']}" if r["first"] else "")
              + (f" (member {r['member']})" if r["member"] else ""))
    if args.json:
        Path(args.json).write_text(json.dumps(results, indent=2), encoding="utf-8")
    differ = sum(1 for r in results if r["differing"])
    print(f"{len(results)} comparisons: {differ} differ")
    return 1 if differ else 0


if __name__ == "__main__":
    if sys.argv[1:2] == ["--child"]:
        _child(Path(sys.argv[2]), json.loads(sys.argv[3]))
    else:
        sys.exit(main(sys.argv[1:]))
