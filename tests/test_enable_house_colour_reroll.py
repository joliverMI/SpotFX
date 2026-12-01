"""THE COLOUR RE-ROLL's opt-in script (scripts/enable_house_colour_reroll.py).

The Admiral, 2026-12-01: "I have 3 colors for 'Standard' lighting in house
modes. However, it seems like there is nothing that will cause them to
change between them ... a separate setting for 're-roll frequency'. Default
3 minutes. Also add a fade time for when it rerolls."

The code half ships defaulted to "drift" so nothing in his library changes
behaviour on the day it merges; this script is the deliberate opt-in. The
proofs: it is a dry run by default, it touches STANDARD ALONE and only the
three `flow` keys it owns, it leaves `journey_deg_per_min` as authored (so
flipping back to "drift" restores today's behaviour exactly), it is
idempotent, and it refuses rather than guesses at a name or a shape it does
not recognise.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

MODES_BEFORE = {
    "schema_version": 1,
    "modes": [
        {"id": "a", "name": "Standard", "music": "calm", "notes": "his own",
         "flow": {"scene_every_min": 0.0, "journey_deg_per_min": 0.0,
                  "intensity": 0.25}},
        {"id": "b", "name": "Evening", "music": "calm",
         "flow": {"scene_every_min": 0.0, "journey_deg_per_min": 7.5,
                  "intensity": 0.25}},
        {"id": "c", "name": "Away", "music": "ignore",
         "flow": {"scene_every_min": 0.0, "journey_deg_per_min": 0.0,
                  "intensity": 0.1}},
    ],
    "settings": {"enabled": True},
}


@pytest.fixture
def modes_root(tmp_path):
    root = tmp_path / "root"
    (root / "storage" / "spectra").mkdir(parents=True)
    (root / "storage" / "spectra" / "house_modes.json").write_text(
        json.dumps(MODES_BEFORE, indent=2), encoding="utf-8")
    return root


def _run(root: Path, *args) -> int:
    import scripts.enable_house_colour_reroll as mig
    return mig.main(["--root", str(root), *args])


def _modes(root: Path) -> dict:
    data = json.loads((root / "storage" / "spectra" / "house_modes.json")
                      .read_text(encoding="utf-8"))
    return {m["name"]: m for m in data["modes"]}


def test_it_defaults_to_standard_alone_and_to_his_own_numbers():
    import scripts.enable_house_colour_reroll as mig
    assert mig.DEFAULT_MODES == ("Standard",)
    assert mig.TARGET == {"colour_change": "reroll", "reroll_every_min": 3.0,
                          "reroll_fade_s": 3.0}


def test_it_is_a_dry_run_by_default(modes_root):
    assert _run(modes_root) == 0
    assert _modes(modes_root) == {m["name"]: m for m in MODES_BEFORE["modes"]}


def test_it_turns_the_reroll_on_for_standard_and_leaves_every_other_mode(modes_root):
    assert _run(modes_root, "--apply") == 0
    after = _modes(modes_root)
    flow = after["Standard"]["flow"]
    assert flow["colour_change"] == "reroll"
    assert (flow["reroll_every_min"], flow["reroll_fade_s"]) == (3.0, 3.0)
    assert flow["journey_deg_per_min"] == 0.0, "left exactly as authored"
    assert flow["scene_every_min"] == 0.0 and flow["intensity"] == 0.25
    assert after["Standard"]["music"] == "calm", "nothing else on the mode moves"
    assert "updated_ms" not in after["Standard"], "never bumped — a raw-dict edit"
    for before in MODES_BEFORE["modes"][1:]:
        assert after[before["name"]] == before, "not named — untouched"


def test_it_is_idempotent(modes_root):
    assert _run(modes_root, "--apply") == 0
    once = (modes_root / "storage" / "spectra" / "house_modes.json").read_text()
    assert _run(modes_root, "--apply") == 0
    assert (modes_root / "storage" / "spectra" / "house_modes.json").read_text() == once


def test_it_writes_a_backup_it_can_be_undone_from(modes_root):
    assert _run(modes_root, "--apply") == 0
    backups = list((modes_root / "storage" / "spectra" / "backups").glob("*.json"))
    assert len(backups) == 1
    assert json.loads(backups[0].read_text()) == MODES_BEFORE


def test_it_can_name_other_modes(modes_root):
    assert _run(modes_root, "--modes", "Standard,Evening", "--apply") == 0
    after = _modes(modes_root)
    assert after["Evening"]["flow"]["colour_change"] == "reroll"
    assert after["Evening"]["flow"]["journey_deg_per_min"] == 7.5, "his drift pace kept"
    assert after["Away"] == MODES_BEFORE["modes"][2]


def test_it_refuses_an_unknown_mode_name_rather_than_guessing(modes_root):
    assert _run(modes_root, "--modes", "Standrd", "--apply") == 2
    assert _modes(modes_root) == {m["name"]: m for m in MODES_BEFORE["modes"]}


def test_it_refuses_a_mode_with_no_flow_object(tmp_path):
    root = tmp_path / "root"
    (root / "storage" / "spectra").mkdir(parents=True)
    path = root / "storage" / "spectra" / "house_modes.json"
    path.write_text(json.dumps({"modes": [{"id": "a", "name": "Standard"}]}, indent=2))
    assert _run(root, "--apply") == 2
    assert "flow" not in path.read_text()


def test_the_result_loads_through_the_model(modes_root):
    """The written file is still a HouseLibrary — the point of validating
    the shape rather than trusting the raw edit."""
    from spectra.models.house_mode import HouseLibrary
    assert _run(modes_root, "--apply") == 0
    data = json.loads((modes_root / "storage" / "spectra" / "house_modes.json")
                      .read_text(encoding="utf-8"))
    lib = HouseLibrary(**data)
    std = next(m for m in lib.modes if m.name == "Standard")
    assert std.flow.colour_change == "reroll"
    assert std.flow.reroll_every_min == 3.0 and std.flow.reroll_fade_s == 3.0
