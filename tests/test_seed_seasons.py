"""The two deploy scripts for HOUSE SEASONS:

  scripts/seed_seasons.py                   writes storage/spectra/seasons.json
  scripts/restore_house_resting_colours.py  puts his own resting colour pools
                                            back underneath those seasons

Both follow scripts/enable_house_colour_reroll.py's discipline, and these
proofs are the reasons that discipline exists:

  1. DRY RUN BY DEFAULT — neither writes a byte without --apply.
  2. IDEMPOTENT — a second run finds nothing to do.
  3. BACKED UP — an existing file is copied before it is replaced.
  4. RESOLVED BY NAME — a colour card is looked up in his own file; a
     missing or ambiguous name REFUSES the run rather than guessing an id.
  5. The restore touches ONLY `color_sets` on the three named modes, and
     leaves `updated_ms` alone so the running engine spends no glide on it.
  6. The seed never touches a mode at all, and never overwrites a season he
     has edited unless asked.
  7. What the seed lands actually drives the overlay.
"""
from __future__ import annotations

import json
from datetime import date

import pytest

SEED = "scripts/seed_seasons.py"
RESTORE = "scripts/restore_house_resting_colours.py"


def _load(name):
    import importlib.util
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    spec = importlib.util.spec_from_file_location(
        "script_" + Path(name).stem, root / name)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def root(tmp_path):
    """A fake checkout whose storage/ mirrors the shape of his, with the
    three pre-holiday cards, the holiday cards the seasons name, and the
    three resting modes carrying holiday pools — the live 2026-12-01 state."""
    (tmp_path / "storage" / "spectra").mkdir(parents=True)
    cards = {
        "calm-id": {"id": "calm-id", "name": "Calm", "kind": "group", "members": []},
        "calm-eve": {"id": "calm-eve", "name": "Calm - Evening", "kind": "group",
                     "members": []},
        "nightlight": {"id": "nightlight", "name": "Night Light", "kind": "group",
                       "members": []},
        "xmas-group": {"id": "xmas-group", "name": "Christmas", "kind": "group",
                       "members": []},
        "xmas-classic": {"id": "xmas-classic", "name": "Christmas Classic",
                         "kind": "set", "entries": []},
        "xmas-warm": {"id": "xmas-warm", "name": "Christmas Warm", "kind": "set",
                      "entries": []},
        "frost": {"id": "frost", "name": "Winter Frost", "kind": "set", "entries": []},
    }
    for name in ("New Year's Eve", "Valentine's", "St. Patrick's",
                 "Easter Pastels", "Independence Day", "Halloween",
                 "Thanksgiving Harvest", "Hanukkah"):
        key = name.lower().replace(" ", "-").replace("'", "").replace(".", "")
        cards[key] = {"id": key, "name": name, "kind": "set", "entries": []}
    (tmp_path / "storage" / "color_sets.json").write_text(json.dumps(cards))
    modes = {"schema_version": 1, "settings": {}, "modes": [
        {"id": "mode-std", "name": "Standard", "ha_aliases": ["Daytime"],
         "scenes": [{"scene_id": "house-fish", "weight": 1.0}],
         "color_sets": [{"card_id": "xmas-classic", "weight": 1.0},
                        {"card_id": "frost", "weight": 1.0}],
         "flow": {"scene_every_min": 1.0, "journey_deg_per_min": 0.0,
                  "intensity": 1.0},
         "fixtures": [], "hue": [], "music": "calm", "music_hue": "room",
         "transitions": {}, "notes": "", "created_ms": 1, "updated_ms": 1000},
        {"id": "mode-eve", "name": "Evening", "ha_aliases": ["Evening"],
         "scenes": [], "color_sets": [{"card_id": "xmas-warm", "weight": 1.0}],
         "flow": {}, "fixtures": [], "hue": [], "music": "calm",
         "music_hue": "room", "transitions": {}, "notes": "",
         "created_ms": 1, "updated_ms": 2000},
        {"id": "mode-dim", "name": "Dim", "ha_aliases": [],
         "scenes": [], "color_sets": [{"card_id": "xmas-warm", "weight": 1.0}],
         "flow": {}, "fixtures": [], "hue": [], "music": "calm",
         "music_hue": "room", "transitions": {}, "notes": "",
         "created_ms": 1, "updated_ms": 3000},
        {"id": "mode-night", "name": "Night light", "ha_aliases": ["Bedtime"],
         "scenes": [], "color_sets": [{"card_id": "nightlight", "weight": 1.0}],
         "flow": {}, "fixtures": [], "hue": [], "music": "ignore",
         "music_hue": "hold", "transitions": {}, "notes": "",
         "created_ms": 1, "updated_ms": 4000},
    ]}
    (tmp_path / "storage" / "spectra" / "house_modes.json").write_text(
        json.dumps(modes, indent=2))
    return tmp_path


def _seasons(root):
    return root / "storage" / "spectra" / "seasons.json"


def _modes(root):
    return root / "storage" / "spectra" / "house_modes.json"


# ═══ the seed ══════════════════════════════════════════════════════════════

def test_the_seed_is_a_dry_run_by_default(root, capsys):
    seed = _load(SEED)
    assert seed.main(["--root", str(root)]) == 0
    assert "dry run" in capsys.readouterr().out
    assert not _seasons(root).exists()


def test_the_seed_writes_ten_seasons_over_the_three_resting_modes(root, capsys):
    seed = _load(SEED)
    assert seed.main(["--root", str(root), "--apply"]) == 0
    out = capsys.readouterr().out
    assert "written" in out
    lib = json.loads(_seasons(root).read_text())
    names = [s["name"] for s in lib["seasons"]]
    assert len(names) == 10
    assert names[0] == "Christmas"
    assert set(names) >= {"Christmas", "Halloween", "Winter", "Hanukkah",
                          "New Year's Eve", "Thanksgiving", "Easter",
                          "Valentine's", "St. Patrick's", "Independence Day"}
    for season in lib["seasons"]:
        assert sorted(season["modes"]) == ["Dim", "Evening", "Standard"], season["name"]
        for overlay in season["modes"].values():
            assert overlay["mix"] == "replace"
            assert len(overlay["color_sets"]) == 1
            # the three things the seed deliberately leaves to him
            assert overlay["scenes"] is None
            assert overlay["fixtures"] == []
            assert overlay["flow"] is None
            assert overlay["hue"] == []


def test_the_date_clock_ships_on_and_can_be_seeded_off(root):
    seed = _load(SEED)
    seed.main(["--root", str(root), "--apply"])
    assert json.loads(_seasons(root).read_text())["auto_enabled"] is True
    _seasons(root).unlink()
    seed.main(["--root", str(root), "--apply", "--dates-off"])
    assert json.loads(_seasons(root).read_text())["auto_enabled"] is False


def _backup_count(root):
    backups = root / "storage" / "spectra" / "backups"
    return len(list(backups.glob("seasons-pre-seed-*"))) if backups.exists() else 0


def test_a_bare_rerun_never_undoes_his_own_auto_enabled_toggle(root, capsys):
    """His UI/Sonic edit to `auto_enabled` is not the seed's to decide —
    a no-flag re-run must leave it exactly as it is, in EITHER direction,
    and write nothing at all when that is the only thing that would have
    differed."""
    seed = _load(SEED)
    seed.main(["--root", str(root), "--apply"])
    assert json.loads(_seasons(root).read_text())["auto_enabled"] is True

    lib = json.loads(_seasons(root).read_text())
    lib["auto_enabled"] = False
    _seasons(root).write_text(json.dumps(lib, indent=2))
    before = _seasons(root).read_text()
    backups_before = _backup_count(root)

    assert seed.main(["--root", str(root), "--apply"]) == 0
    out = capsys.readouterr().out
    assert "nothing to do" in out
    assert "the date clock is left as it is (OFF)" in out
    assert json.loads(_seasons(root).read_text())["auto_enabled"] is False
    assert _seasons(root).read_text() == before, "no write at all"
    assert _backup_count(root) == backups_before, "no backup for a no-op"

    # the mirror: an existing True survives a bare re-run too.
    lib = json.loads(_seasons(root).read_text())
    lib["auto_enabled"] = True
    _seasons(root).write_text(json.dumps(lib, indent=2))
    before = _seasons(root).read_text()
    backups_before = _backup_count(root)

    assert seed.main(["--root", str(root), "--apply"]) == 0
    out = capsys.readouterr().out
    assert "nothing to do" in out
    assert "the date clock is left as it is (ON)" in out
    assert json.loads(_seasons(root).read_text())["auto_enabled"] is True
    assert _seasons(root).read_text() == before
    assert _backup_count(root) == backups_before


def test_an_explicit_flag_still_forces_auto_enabled_over_an_existing_file(root):
    """Unlike a bare re-run, a flag typed at deploy IS him toggling it, so
    it must still take effect over an existing library, in both directions."""
    seed = _load(SEED)
    seed.main(["--root", str(root), "--apply"])
    assert json.loads(_seasons(root).read_text())["auto_enabled"] is True

    seed.main(["--root", str(root), "--apply", "--dates-off"])
    assert json.loads(_seasons(root).read_text())["auto_enabled"] is False

    seed.main(["--root", str(root), "--apply", "--dates-on"])
    assert json.loads(_seasons(root).read_text())["auto_enabled"] is True


def test_winter_and_hanukkah_carry_no_dates(root):
    """Hanukkah is lunisolar; Winter is Home Assistant's (the Admiral,
    2026-12-01: "use home assistant")."""
    seed = _load(SEED)
    seed.main(["--root", str(root), "--apply"])
    by_name = {s["name"]: s for s in json.loads(_seasons(root).read_text())["seasons"]}
    for name in ("Winter", "Hanukkah"):
        assert by_name[name]["windows"] == [], name
        assert by_name[name]["auto"] is False, name
        assert "home assistant" in by_name[name]["notes"].lower() or \
            "by hand" in by_name[name]["notes"].lower()
    assert by_name["Christmas"]["auto"] is True
    assert by_name["Christmas"]["windows"][0]["start"]["kind"] == "nth_weekday"
    assert by_name["Christmas"]["windows"][0]["start"]["offset_days"] == 1


def test_the_seed_never_touches_a_house_mode(root):
    seed = _load(SEED)
    before = _modes(root).read_text()
    seed.main(["--root", str(root), "--apply"])
    assert _modes(root).read_text() == before


def test_the_seed_is_idempotent_and_keeps_his_own_edits(root, capsys):
    seed = _load(SEED)
    seed.main(["--root", str(root), "--apply"])
    lib = json.loads(_seasons(root).read_text())
    xmas = next(s for s in lib["seasons"] if s["name"] == "Christmas")
    xmas["notes"] = "his own note"
    xmas["modes"]["Standard"]["color_sets"] = [{"card_id": "frost", "weight": 1.0}]
    _seasons(root).write_text(json.dumps(lib, indent=2))
    first = _seasons(root).read_text()

    assert seed.main(["--root", str(root), "--apply"]) == 0
    out = capsys.readouterr().out
    assert "nothing to do" in out and "kept his own: Christmas" in out
    assert _seasons(root).read_text() == first


def test_overwrite_replaces_a_season_but_keeps_its_identity(root):
    """A season that is ON is referenced by id in house_state.json, so
    --overwrite must not give it a new one."""
    seed = _load(SEED)
    seed.main(["--root", str(root), "--apply"])
    lib = json.loads(_seasons(root).read_text())
    xmas = next(s for s in lib["seasons"] if s["name"] == "Christmas")
    was_id, was_created = xmas["id"], xmas["created_ms"]
    xmas["notes"] = "his own note"
    _seasons(root).write_text(json.dumps(lib, indent=2))

    seed.main(["--root", str(root), "--apply", "--overwrite"])
    again = next(s for s in json.loads(_seasons(root).read_text())["seasons"]
                 if s["name"] == "Christmas")
    assert again["id"] == was_id and again["created_ms"] == was_created
    assert again["notes"] != "his own note"


def test_the_seed_backs_up_an_existing_library(root):
    seed = _load(SEED)
    seed.main(["--root", str(root), "--apply"])
    lib = json.loads(_seasons(root).read_text())
    lib["seasons"] = [s for s in lib["seasons"] if s["name"] != "Halloween"]
    _seasons(root).write_text(json.dumps(lib, indent=2))
    before = _seasons(root).read_text()

    seed.main(["--root", str(root), "--apply"])
    backups = list((root / "storage" / "spectra" / "backups").glob("seasons-pre-seed-*"))
    assert len(backups) == 1
    assert backups[0].read_text() == before


def test_a_missing_colour_card_refuses_the_seed(root, capsys):
    seed = _load(SEED)
    cards = json.loads((root / "storage" / "color_sets.json").read_text())
    del cards["halloween"]
    (root / "storage" / "color_sets.json").write_text(json.dumps(cards))
    assert seed.main(["--root", str(root), "--apply"]) == 2
    assert "REFUSED" in capsys.readouterr().out
    assert not _seasons(root).exists()


def test_two_cards_with_one_name_refuse_rather_than_guess(root, capsys):
    seed = _load(SEED)
    cards = json.loads((root / "storage" / "color_sets.json").read_text())
    cards["halloween-2"] = {"id": "halloween-2", "name": "Halloween",
                            "kind": "set", "entries": []}
    (root / "storage" / "color_sets.json").write_text(json.dumps(cards))
    assert seed.main(["--root", str(root), "--apply"]) == 2
    assert "refusing to guess" in capsys.readouterr().out


def test_a_missing_resting_mode_is_a_warning_not_a_refusal(root, capsys):
    seed = _load(SEED)
    modes = json.loads(_modes(root).read_text())
    modes["modes"] = [m for m in modes["modes"] if m["name"] != "Dim"]
    _modes(root).write_text(json.dumps(modes, indent=2))
    assert seed.main(["--root", str(root), "--apply"]) == 0
    assert "warning: no house mode is named 'Dim'" in capsys.readouterr().out


def test_what_the_seed_lands_validates_and_drives_the_overlay(root, monkeypatch):
    """The point of the whole script: load what it wrote through the real
    store and prove it overlays the three resting modes and nothing else."""
    seed = _load(SEED)
    seed.main(["--root", str(root), "--apply"])
    from spectra import config as scfg
    from spectra.services import house_store, seasons, seasons_store
    monkeypatch.setattr(scfg, "SEASONS_FILE", _seasons(root))
    monkeypatch.setattr(scfg, "HOUSE_MODES_FILE", _modes(root))
    monkeypatch.setattr(scfg, "HOUSE_STATE_FILE", root / "house_state.json")
    monkeypatch.setattr(scfg, "COLOR_SETS_FILE", root / "storage" / "color_sets.json")
    monkeypatch.setattr("spectra.services.season_clock.today_house",
                        lambda now=None: date(2026, 12, 1))
    house_store.reset_memory()

    assert len(seasons_store.list_seasons()) == 10
    assert seasons.clock_season().name == "Christmas", \
        "1 Dec 2026 is inside the day-after-Thanksgiving window"
    st = house_store.state()
    st.season_id = seasons_store.find_season("Christmas").id
    for name, overlaid in (("Standard", True), ("Evening", True), ("Dim", True),
                           ("Night light", False)):
        mode = house_store.find_mode(name)
        live = seasons.overlay(mode)
        if overlaid:
            assert [p.card_id for p in live.color_sets] == ["xmas-group"], name
            assert bool(seasons.stamp(live)), name
        else:
            assert live.color_sets == mode.color_sets, name
            assert seasons.stamp(live) == "", name
        assert live.scenes == mode.scenes, "his scene pool stands"
        assert live.music == mode.music and live.ha_aliases == mode.ha_aliases
    assert seasons.overlaid_mode_names() == ["Standard", "Evening", "Dim"]


# ═══ the restore ═══════════════════════════════════════════════════════════

def test_the_restore_is_a_dry_run_by_default(root, capsys):
    restore = _load(RESTORE)
    before = _modes(root).read_text()
    assert restore.main(["--root", str(root)]) == 0
    out = capsys.readouterr().out
    assert "dry run" in out and "Standard: color_sets" in out
    assert _modes(root).read_text() == before


def test_the_restore_puts_the_three_pools_back(root):
    restore = _load(RESTORE)
    assert restore.main(["--root", str(root), "--apply"]) == 0
    modes = {m["name"]: m for m in json.loads(_modes(root).read_text())["modes"]}
    assert modes["Standard"]["color_sets"] == [{"card_id": "calm-id", "weight": 1.0}]
    assert modes["Evening"]["color_sets"] == [{"card_id": "calm-eve", "weight": 1.0}]
    assert modes["Dim"]["color_sets"] == [{"card_id": "nightlight", "weight": 1.0}]


def test_the_restore_leaves_updated_ms_and_every_other_field_alone(root):
    restore = _load(RESTORE)
    before = {m["name"]: m for m in json.loads(_modes(root).read_text())["modes"]}
    restore.main(["--root", str(root), "--apply"])
    after = {m["name"]: m for m in json.loads(_modes(root).read_text())["modes"]}
    assert set(before) == set(after)
    for name, mode in after.items():
        assert mode["updated_ms"] == before[name]["updated_ms"], name
        a = dict(before[name]); b = dict(mode)
        a.pop("color_sets"); b.pop("color_sets")
        assert a == b, f"{name}: something other than the colour pool moved"


def test_the_restore_does_not_touch_night_light_or_any_other_mode(root):
    restore = _load(RESTORE)
    before = {m["name"]: m for m in json.loads(_modes(root).read_text())["modes"]}
    restore.main(["--root", str(root), "--apply"])
    after = {m["name"]: m for m in json.loads(_modes(root).read_text())["modes"]}
    assert after["Night light"] == before["Night light"]


def test_the_restore_is_idempotent(root, capsys):
    restore = _load(RESTORE)
    restore.main(["--root", str(root), "--apply"])
    once = _modes(root).read_text()
    assert restore.main(["--root", str(root), "--apply"]) == 0
    assert "nothing to do" in capsys.readouterr().out
    assert _modes(root).read_text() == once


def test_the_restore_backs_up_before_it_writes(root):
    restore = _load(RESTORE)
    before = _modes(root).read_text()
    restore.main(["--root", str(root), "--apply"])
    backups = list((root / "storage" / "spectra" / "backups")
                   .glob("house_modes-pre-colour-restore-*"))
    assert len(backups) == 1 and backups[0].read_text() == before


def test_the_restore_prints_the_next_step_for_whoever_deploys(root, capsys):
    restore = _load(RESTORE)
    restore.main(["--root", str(root), "--apply"])
    out = capsys.readouterr().out
    assert "/spectra/api/house/season" in out
    assert '"season": "Christmas"' in out


def test_the_restore_refuses_a_mode_it_has_no_recorded_pool_for(root, capsys):
    restore = _load(RESTORE)
    assert restore.main(["--root", str(root), "--modes", "Away"]) == 2
    assert "no recorded pool for 'Away'" in capsys.readouterr().out


def test_the_restore_refuses_a_missing_mode(root, capsys):
    restore = _load(RESTORE)
    modes = json.loads(_modes(root).read_text())
    modes["modes"] = [m for m in modes["modes"] if m["name"] != "Dim"]
    before = json.dumps(modes, indent=2)
    _modes(root).write_text(before)
    assert restore.main(["--root", str(root), "--apply"]) == 2
    assert "no mode is named 'Dim'" in capsys.readouterr().out
    assert _modes(root).read_text() == before


def test_the_restore_refuses_a_missing_colour_card(root, capsys):
    restore = _load(RESTORE)
    cards = json.loads((root / "storage" / "color_sets.json").read_text())
    del cards["calm-id"]
    (root / "storage" / "color_sets.json").write_text(json.dumps(cards))
    assert restore.main(["--root", str(root), "--apply"]) == 2
    assert "no colour set or group is named 'Calm'" in capsys.readouterr().out


def test_the_restore_can_do_one_mode_at_a_time(root):
    restore = _load(RESTORE)
    assert restore.main(["--root", str(root), "--apply", "--modes", "Dim"]) == 0
    modes = {m["name"]: m for m in json.loads(_modes(root).read_text())["modes"]}
    assert modes["Dim"]["color_sets"] == [{"card_id": "nightlight", "weight": 1.0}]
    assert modes["Standard"]["color_sets"][0]["card_id"] == "xmas-classic"
