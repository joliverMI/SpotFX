"""His house content, as the seed scripts write it, in a temporary storage:
the house look export's tests and its stepped frame check read this world.

  scenes        his scenes (tests/fixtures/pre_drop/his_scenes.json) with
                the two holiday scenes scripts/seed_holiday_effect_scenes.py
                adds; the house and holiday scenes switched on, so the
                house pools can fire them
  colour sets   his Calm group and its three members (the real ids'
                stand-ins and real entries tests/test_seed_house_lighting.py
                holds), plus what scripts/seed_house_lighting.py and
                scripts/seed_holiday_color_sets.py add
  house modes   scripts/seed_house_lighting.py's seven, with the holiday
                scenes in every mode whose pool names House Fish
  seasons       scripts/seed_seasons.py's ten, with dates off
  categories    the stepped room's (tests/stepped_run.py), plus the two the
                colour sets name that the room does not have
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS))

import engine_run  # noqa: E402 -- puts the repository root on the path

#: The stepped room's light groups in each category his colour sets name.
CATEGORIES = {
    "Matrix": ["crystal-mapper"],
    "Particles": ["crystal-mapper"],
    "Strips": ["tv-mapper", "radial-dummy"],
    "Singles": ["hues", "single-color-effect"],
    "Strips and Matrix": ["tv-mapper", "radial-dummy", "crystal-mapper"],
    "Hue": ["hues"],
}

HOUSE_SCENES = ("House Star", "House Fish", "Holiday Twinkle", "Holiday Chase")


def scenes() -> dict:
    from scripts.seed_holiday_effect_scenes import scene_entries
    out = engine_run._scenes()
    out.update(scene_entries(out))
    for scene in out.values():
        if scene["name"] in HOUSE_SCENES:
            scene["disabled"] = False
    return out


def colour_cards() -> dict:
    from scripts import seed_holiday_color_sets, seed_house_lighting
    from test_seed_house_lighting import CALM, _member
    cards = {
        "p": _member("p", "Calm - Purple",
                     "linear-gradient(90deg, #ff00b3 21.00%,#0000ff 100.00%)"),
        "g": _member("g", "Calm - Green",
                     "linear-gradient(90deg, #00ff6e 21.00%,#00dcff 69.00%)"),
        "c": _member("c", "Calm - Cyan",
                     "linear-gradient(90deg, #0058ff 17.00%,#00f1f9 67.00%)"),
        **json.loads(json.dumps(CALM)),
    }
    cards.update(seed_house_lighting.colour_cards(cards))
    cards.update(seed_holiday_color_sets.colour_cards())
    return cards


def modes(cards: dict, scene_store: dict) -> dict:
    from scripts import seed_house_lighting
    from scripts.seed_holiday_effect_scenes import HOUSE_FISH, scene_entries
    from spectra.models.house_mode import HouseLibrary
    fish = next(s["id"] for s in scene_store.values() if s["name"] == HOUSE_FISH)
    holiday = list(scene_entries(scene_store))
    library = []
    for mode in seed_house_lighting.modes(cards, scene_store):
        if any(p["scene_id"] == fish for p in mode["scenes"]):
            mode["scenes"] += [{"scene_id": sid, "weight": 1.0} for sid in holiday]
        library.append(mode)
    return HouseLibrary(modes=library).model_dump()


def seasons(cards: dict) -> dict:
    from scripts import seed_seasons
    names = {card for _, card, _, _ in seed_seasons.SEASONS}
    ids = {c["name"]: cid for cid, c in cards.items() if c["name"] in names}
    return seed_seasons.build(ids, dates_on=False)


def by_name(store: dict, name: str) -> str:
    return next(cid for cid, c in store.items() if c["name"] == name)


def write(scenes_file: Path, colour_file: Path, modes_file: Path,
          seasons_file: Path, categories_file: Path) -> dict:
    """Write the world; returns {"scenes", "cards"} as written."""
    scene_store, cards = scenes(), colour_cards()
    for path, data in ((scenes_file, scene_store), (colour_file, cards),
                       (modes_file, modes(cards, scene_store)),
                       (seasons_file, seasons(cards)),
                       (categories_file, {
                           name: {"id": name, "name": name, "virtuals": ids, "effects": []}
                           for name, ids in CATEGORIES.items()})):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return {"scenes": scene_store, "cards": cards}
