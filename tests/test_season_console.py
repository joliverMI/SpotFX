"""SONIC'S REACH OVER HOUSE SEASONS (the season operations in
spectra/services/house_console.py; .claude/skills/sonic-ops is the
checklist they follow).

  1. The six operations are declared, discoverable and dispatchable.
  2. Names are never guessed: an unknown season, mode, scene or colour set
     is REJECTED with the closest spellings.
  3. A round trip — what a write wrote is what a read shows.
  4. Every write goes through the season model and seasons_store, so a
     Sonic edit can never be a shape the Seasons tab could not have saved.
  5. What is deliberately NOT reachable from here: deleting a season, and a
     season's date windows.
"""
from __future__ import annotations

import asyncio
import json
from datetime import date

import pytest


def _run(coro):
    return asyncio.run(coro)


@pytest.fixture
def console(tmp_path, monkeypatch):
    """Isolated stores, one house mode, one scene, two colour cards."""
    from spectra import config as scfg
    from spectra.models.house_mode import ColorPick, HouseFlow, HouseMode, ScenePick
    from spectra.models.scene import SceneV2
    from spectra.services import house, house_store, scene_store, seasons_store
    monkeypatch.setattr(scfg, "HOUSE_MODES_FILE", tmp_path / "house_modes.json")
    monkeypatch.setattr(scfg, "HOUSE_STATE_FILE", tmp_path / "house_state.json")
    monkeypatch.setattr(scfg, "SEASONS_FILE", tmp_path / "seasons.json")
    monkeypatch.setattr(scfg, "SCENES_FILE", tmp_path / "scenes.json")
    monkeypatch.setattr(scfg, "COLOR_SETS_FILE", tmp_path / "color_sets.json")
    monkeypatch.setattr(scfg, "ROOM_CONTROLS_FILE", tmp_path / "room_controls.json")
    (tmp_path / "color_sets.json").write_text(json.dumps({
        "calm": {"id": "calm", "name": "Calm", "kind": "group",
                 "members": [{"color_set_id": "xmas"}]},
        "xmas": {"id": "xmas", "name": "Christmas Classic", "kind": "set",
                 "entries": []}}))
    monkeypatch.setattr("spectra.services.season_clock.today_house",
                        lambda now=None: date(2027, 6, 1))
    house_store.reset_memory()
    house.reset()
    monkeypatch.setattr(house, "gate", lambda: ("refused", "no room in a test"))
    scene = SceneV2(name="House Fish")
    scene_store.save(scene)
    house_store.put_mode(HouseMode(
        name="Standard", ha_aliases=["Daytime"], music="calm",
        flow=HouseFlow(scene_every_min=1.0, journey_deg_per_min=0.0, intensity=1.0),
        scenes=[ScenePick(scene_id=scene.id)],
        color_sets=[ColorPick(card_id="calm")]))
    house_store.put_mode(HouseMode(
        name="Night light", music="ignore",
        flow=HouseFlow(scene_every_min=0.0, journey_deg_per_min=0.0),
        scenes=[ScenePick(scene_id=scene.id)],
        color_sets=[ColorPick(card_id="calm")]))
    seasons_store.save_library(seasons_store.SeasonLibrary(auto_enabled=False))

    class C:
        pass
    c = C()
    c.scene = scene
    return c


def _call(_op_name, **kw):
    """Dispatch one declared operation by name, the way settings_agent does.
    The parameter is positional-ish on purpose: `create_season` itself takes
    a `name`, so a `name=` keyword here would collide."""
    from spectra.services.settings_agent import ALL_OPERATIONS
    op = ALL_OPERATIONS[_op_name]
    out = op.handler(**kw)
    return _run(out) if asyncio.iscoroutine(out) else out


# ═══ 1. declared, discoverable, dispatchable ═══════════════════════════════

SEASON_OPS = ("list_seasons", "set_season", "set_season_dates_enabled",
              "create_season", "set_season_pool", "set_season_fixture")


def test_every_season_operation_is_declared_in_the_house_domain():
    from spectra.services.house_console import OPERATIONS
    from spectra.services.settings_agent import ALL_OPERATIONS
    for name in SEASON_OPS:
        assert name in OPERATIONS, name
        assert name in ALL_OPERATIONS, name
        op = ALL_OPERATIONS[name]
        assert op.domain == "house"
        assert op.name == name
        assert op.summary and op.instructions
        assert op.input_schema["additionalProperties"] is False
    assert ALL_OPERATIONS["list_seasons"].kind == "read"
    assert all(ALL_OPERATIONS[n].kind == "write" for n in SEASON_OPS
               if n != "list_seasons")


def test_every_season_operation_has_an_mcp_wrapper():
    """The sonic-ops checklist's step 5 — tests/test_settings_agent_cli.py
    asserts the whole manifest, this names the six so a failure points
    straight at them."""
    import spectra.services.settings_mcp_server as mcp_server
    for name in SEASON_OPS:
        assert hasattr(mcp_server, name), f"no MCP wrapper for {name}"


def test_the_operations_are_discoverable_through_list_operations():
    out = _call("list_operations", domain="house")
    names = {o["name"] for o in out["operations"]}
    assert set(SEASON_OPS) <= names


# ═══ 2. names are never guessed ════════════════════════════════════════════

def test_an_unknown_season_is_rejected_with_close_matches(console):
    _call("create_season", name="Christmas")
    out = _call("set_season", season="Chrismas")
    assert out["status"] == "rejected"
    assert out["close_matches"] == ["Christmas"]
    assert out["known_seasons"] == ["Christmas"]


def test_an_unknown_mode_on_a_season_pool_is_rejected(console):
    _call("create_season", name="Christmas")
    out = _call("set_season_pool", season="Christmas", mode="Standarrd",
                pool="color_sets", names=["Christmas Classic"])
    assert out["status"] == "rejected"
    assert out["close_matches"] == ["Standard"]


def test_an_unknown_colour_set_is_rejected_and_nothing_is_written(console):
    from spectra.services import seasons_store
    _call("create_season", name="Christmas")
    out = _call("set_season_pool", season="Christmas", mode="Standard",
                pool="color_sets", names=["Christmas Classsic"])
    assert out["status"] == "rejected"
    assert "Christmas Classic" in out["close_matches"]
    assert seasons_store.find_season("Christmas").modes == {}


def test_a_bad_pool_or_mix_word_is_rejected(console):
    _call("create_season", name="Christmas")
    assert _call("set_season_pool", season="Christmas", mode="Standard",
                 pool="colours", names=[])["status"] == "rejected"
    assert _call("set_season_pool", season="Christmas", mode="Standard",
                 pool="color_sets", names=["Christmas Classic"],
                 mix="blend")["status"] == "rejected"


def test_a_name_clash_is_rejected_never_an_overwrite(console):
    from spectra.services import seasons_store
    first = _call("create_season", name="Christmas")["season_id"]
    _call("set_season_pool", season="Christmas", mode="Standard",
          pool="color_sets", names=["Christmas Classic"])
    out = _call("create_season", name="christmas")
    assert out["status"] == "rejected" and "already exists" in out["reason"]
    rows = seasons_store.list_seasons()
    assert len(rows) == 1 and rows[0].id == first
    assert rows[0].modes, "the overlay survived the clash"


# ═══ 3. the round trip ═════════════════════════════════════════════════════

def test_a_pool_written_by_sonic_is_what_a_read_shows(console):
    _call("create_season", name="Christmas")
    out = _call("set_season_pool", season="Christmas", mode="Standard",
                pool="color_sets", names=["Christmas Classic"])
    assert out["status"] == "applied"
    assert "Standard" in out["summary"] and "replace" in out["summary"]
    rows = {r["name"]: r for r in _call("list_seasons")["seasons"]}
    assert rows["Christmas"]["modes"] == ["Standard"]

    from spectra.services import seasons_store
    overlay = seasons_store.find_season("Christmas").overlay_for("Standard")
    assert [p.card_id for p in overlay.color_sets] == ["xmas"]
    assert overlay.mix == "replace"


def test_an_empty_names_list_hands_the_pool_back_to_the_mode(console):
    from spectra.services import seasons_store
    _call("create_season", name="Christmas")
    _call("set_season_pool", season="Christmas", mode="Standard",
          pool="color_sets", names=["Christmas Classic"])
    out = _call("set_season_pool", season="Christmas", mode="Standard",
                pool="color_sets", names=[])
    assert out["status"] == "applied"
    assert "back to the mode's own" in out["summary"]
    overlay = seasons_store.find_season("Christmas").overlay_for("Standard")
    assert overlay.color_sets is None


def test_a_differently_cased_mode_key_is_updated_not_duplicated(console):
    """A season saved directly (as Home Assistant's POST or the Seasons tab
    could) with a mode key in a different case than the mode's own name
    must still be the key a Sonic pool/fixture edit updates — never a
    second, differently-cased key alongside it, which the model's own
    `_mode_names` uniqueness check would then refuse outright."""
    from spectra.models.season import ColorPick, ModeOverlay, Season
    from spectra.services import seasons_store
    seasons_store.put_season(Season(
        name="Christmas",
        modes={"standard": ModeOverlay(color_sets=[ColorPick(card_id="calm")])}))
    out = _call("set_season_pool", season="Christmas", mode="Standard",
                pool="color_sets", names=["Christmas Classic"])
    assert out["status"] == "applied"
    saved = seasons_store.find_season("Christmas")
    assert list(saved.modes.keys()) == ["standard"]
    assert [p.card_id for p in saved.overlay_for("Standard").color_sets] == ["xmas"]

    out = _call("set_season_fixture", season="Christmas", mode="Standard",
                target_kind="everything", level=55.0)
    assert out["status"] == "applied"
    saved = seasons_store.find_season("Christmas")
    assert list(saved.modes.keys()) == ["standard"]
    assert saved.overlay_for("Standard").fixtures[0].level == 55.0


def test_add_is_recorded_as_add(console):
    from spectra.services import seasons_store
    _call("create_season", name="Christmas")
    _call("set_season_pool", season="Christmas", mode="Standard", pool="scenes",
          names=["House Fish"], mix="add")
    overlay = seasons_store.find_season("Christmas").overlay_for("Standard")
    assert overlay.mix == "add"


def test_setting_one_pools_mix_never_resets_the_others(console):
    """`mix` is ONE field shared between `scenes` and `color_sets` on a
    mode's overlay — editing one pool must never silently reset the mix
    an earlier call set for the OTHER pool, but an explicit mix on that
    later call still wins."""
    from spectra.services import seasons_store
    _call("create_season", name="Christmas")
    _call("set_season_pool", season="Christmas", mode="Standard",
          pool="color_sets", names=["Christmas Classic"], mix="add")
    overlay = seasons_store.find_season("Christmas").overlay_for("Standard")
    assert overlay.mix == "add"

    _call("set_season_pool", season="Christmas", mode="Standard",
          pool="scenes", names=["House Fish"])
    overlay = seasons_store.find_season("Christmas").overlay_for("Standard")
    assert overlay.mix == "add", "an unrelated edit with mix omitted"

    _call("set_season_pool", season="Christmas", mode="Standard",
          pool="scenes", names=["House Fish"], mix="replace")
    overlay = seasons_store.find_season("Christmas").overlay_for("Standard")
    assert overlay.mix == "replace", "an explicit mix still changes it"


def test_a_season_fixture_setting_round_trips_and_removes(console):
    from spectra.services import seasons_store
    _call("create_season", name="Christmas")
    out = _call("set_season_fixture", season="Christmas", mode="Standard",
                target_kind="everything", level=55.0, fps=12)
    assert out["status"] == "applied"
    assert "level 55" in out["summary"] and "fps 12" in out["summary"]
    overlay = seasons_store.find_season("Christmas").overlay_for("Standard")
    assert overlay.fixtures[0].level == 55.0 and overlay.fixtures[0].fps == 12

    # only the fields passed change
    _call("set_season_fixture", season="Christmas", mode="Standard",
          target_kind="everything", level=30.0)
    overlay = seasons_store.find_season("Christmas").overlay_for("Standard")
    assert overlay.fixtures[0].level == 30.0 and overlay.fixtures[0].fps == 12

    out = _call("set_season_fixture", season="Christmas", mode="Standard",
                target_kind="everything", remove=True)
    assert "back to the mode's own" in out["summary"]
    assert seasons_store.find_season("Christmas").overlay_for("Standard").fixtures == []


def test_removing_a_fixture_setting_that_is_not_there_is_rejected(console):
    _call("create_season", name="Christmas")
    out = _call("set_season_fixture", season="Christmas", mode="Standard",
                target_kind="everything", remove=True)
    assert out["status"] == "rejected" and "has no fixture setting" in out["reason"]


def test_turning_a_season_on_and_off_reads_back(console):
    _call("create_season", name="Christmas")
    _call("set_season_pool", season="Christmas", mode="Standard",
          pool="color_sets", names=["Christmas Classic"])
    out = _call("set_season", season="Christmas")
    assert out["status"] == "applied"
    assert out["summary"] == ("put the house in Christmas — it changes Standard")
    assert _call("list_seasons")["season_now"]["season"]["name"] == "Christmas"

    out = _call("set_season", season="Christmas")
    assert out["summary"].startswith("already in Christmas")

    out = _call("set_season", season="off")
    assert "back to exactly what you authored" in out["summary"]
    assert _call("list_seasons")["season_now"]["season"] is None


def test_the_date_clock_switch_round_trips(console):
    assert _call("list_seasons")["dates_enabled"] is False
    out = _call("set_season_dates_enabled", on=True)
    assert out["status"] == "applied" and "now on" in out["summary"]
    assert _call("list_seasons")["dates_enabled"] is True
    out = _call("set_season_dates_enabled", on=False)
    assert "now off" in out["summary"]


def test_list_seasons_resolves_each_window_to_dates(console):
    from spectra.models.season import DateAnchor, Season, SeasonWindow
    from spectra.services import seasons_store
    seasons_store.put_season(Season(
        name="Halloween", auto=True,
        windows=[SeasonWindow(start=DateAnchor(kind="fixed", month=10, day=1),
                              end=DateAnchor(kind="fixed", month=10, day=31))]))
    rows = {r["name"]: r for r in _call("list_seasons")["seasons"]}
    assert rows["Halloween"]["windows"] == ["1 Oct → 31 Oct"]
    assert rows["Halloween"]["in_window"] is False     # the clock is pinned to June


# ═══ 4. the model's own validation ═════════════════════════════════════════

def test_an_out_of_range_value_is_refused_by_the_model(console):
    from spectra.services import seasons_store
    _call("create_season", name="Christmas")
    out = _call("set_season_fixture", season="Christmas", mode="Standard",
                target_kind="everything", motion=4.0)
    assert out["status"] == "rejected"
    assert "motion" in out["reason"]
    assert seasons_store.find_season("Christmas").modes == {}


def test_a_blank_season_name_is_refused(console):
    out = _call("create_season", name="   ")
    assert out["status"] == "rejected"


def test_a_sonic_write_lands_the_same_shape_the_page_would_have_saved(console):
    """Every write goes through Season(**data) + put_season, so the stored
    season validates against the model the API's POST uses."""
    from spectra.models.season import Season
    from spectra.services import seasons_store
    _call("create_season", name="Christmas")
    _call("set_season_pool", season="Christmas", mode="Standard",
          pool="color_sets", names=["Christmas Classic"])
    _call("set_season_fixture", season="Christmas", mode="Standard",
          target_kind="everything", level=55.0)
    stored = seasons_store.find_season("Christmas")
    assert Season(**stored.model_dump()) == stored


# ═══ 5. what Sonic deliberately cannot do ══════════════════════════════════

def test_sonic_cannot_delete_a_season_or_author_its_dates():
    """Named in house_console.py's own docstring under EXCLUDED, BY NAME —
    so a future audit can tell "considered and excluded" from "forgotten"."""
    from spectra.services.settings_agent import ALL_OPERATIONS
    names = set(ALL_OPERATIONS)
    assert "delete_season" not in names
    assert not any("season" in n and "window" in n for n in names)
    assert not any("season" in n and "date" in n and n != "set_season_dates_enabled"
                   for n in names)
    from spectra.services import house_console
    doc = house_console.__doc__
    assert "DELETING A SEASON" in doc
    assert "DATE WINDOWS" in doc


def test_no_season_operation_can_reach_a_modes_music_policy(console):
    """The hard rule, from the operation surface rather than the model: no
    declared season op takes a music field at all."""
    from spectra.services.settings_agent import ALL_OPERATIONS
    for name in SEASON_OPS:
        props = set(ALL_OPERATIONS[name].input_schema.get("properties") or {})
        assert not props & {"music", "music_hue", "ha_aliases", "transitions"}, name
