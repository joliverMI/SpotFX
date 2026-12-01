"""HOUSE SEASONS' overlay and boundary (spectra/services/seasons.py), driven
through the REAL house layer over tests/test_house_lighting.py's fakes.

The proofs, in the order that module states its rules:

  1. THE OVERLAY reaches every consumer at once — the scene pool, the colour
     pool, the per-fixture level and frame-rate cap, the Hue hold and the
     flow numbers — because they all take the mode `current_mode()` returns.
  2. IT NEVER WRITES HIS MODES: the stored mode still carries everything he
     authored, and turning the season off restores it exactly.
  3. A mode the season does not name comes back untouched.
  4. `music`, `music_hue`, `ha_aliases`, `id` and `name` never move.
  5. A BROKEN season falls back to his authored mode instead of raising.
  6. THE BOUNDARY is exactly ONE `_enter` per flip, over the mode's own
     button glide for a press and its clock glide for the date clock, and
     none at all when the season does not touch the showing mode.
  7. THE SLEEP CLAUSE: a flip is recorded and nothing is painted while the
     effective mode is one he made quiet, or one that switches everything
     off.
  8. WHO PUT IT ON: a person's pick holds until the date clock's answer
     changes; with the clock off it simply stands.
"""
from __future__ import annotations

from datetime import date

import pytest

from spectra.models.house_mode import (ColorPick, FixtureHook, HouseFlow, HouseTarget,
                                       HueLook, ScenePick)
from spectra.models.season import (DateAnchor, FlowOverlay, ModeOverlay, Season,
                                   SeasonWindow)
from tests.test_house_lighting import _mode, _run, _settle, world  # noqa: F401

THANKSGIVING = {"kind": "nth_weekday", "month": 11, "weekday": 3, "n": 4}


@pytest.fixture
def seasons_world(world, tmp_path, monkeypatch):  # noqa: F811
    """`world`, plus an empty season library in a temp file and the date
    clock pinned to a day that is in no window."""
    from spectra import config as scfg
    from spectra.services import seasons_store
    monkeypatch.setattr(scfg, "SEASONS_FILE", tmp_path / "seasons.json")
    monkeypatch.setattr("spectra.services.season_clock.today_house",
                        lambda now=None: date(2027, 6, 1))
    seasons_store.save_library(seasons_store.SeasonLibrary(auto_enabled=False))
    return world


def _put(**kw) -> Season:
    from spectra.services import seasons_store
    return seasons_store.put_season(Season(**kw))


def _standard(world, **kw):  # noqa: F811
    base = dict(
        scenes=[ScenePick(scene_id=world.scenes["Star"].id)],
        color_sets=[ColorPick(card_id="calm")],
        flow=HouseFlow(scene_every_min=0.0, journey_deg_per_min=0.0,
                       intensity=1.0, colour_change="reroll",
                       reroll_every_min=3.0, reroll_fade_s=3.0),
        fixtures=[FixtureHook(target=HouseTarget(kind="fixture", id="dev-tv"),
                              level=100.0, fps=20),
                  FixtureHook(target=HouseTarget(kind="category", id="Matrix"),
                              level=90.0, motion=0.05)],
        hue=[HueLook(area="*", look="hold", kelvin=3400)],
        music="calm", music_hue="room")
    base.update(kw)
    return _mode(world, "Standard", **base)


# ═══ 1-2. the overlay reaches everything, and writes nothing ═══════════════

def test_the_overlay_reaches_every_consumer_and_lifts_off_again(seasons_world):
    world = seasons_world
    from spectra.services import house, house_store, seasons
    mode = _standard(world)
    _run(house.set_mode(mode=mode.id, source="spectra"))
    _settle(world)
    assert world.fires[-1][0] == world.scenes["Star"].id
    assert house.build_plan(house.current_mode()).caps["dev-tv"] == 20
    fires_before = len(world.fires)

    _put(name="Christmas", modes={"Standard": ModeOverlay(
        scenes=[ScenePick(scene_id=world.scenes["Fish"].id)],
        color_sets=[ColorPick(card_id="eve")],
        fixtures=[FixtureHook(target=HouseTarget(kind="fixture", id="dev-tv"),
                              level=60.0, fps=10)],
        hue=[HueLook(area="*", look="hold", kelvin=2200)],
        flow=FlowOverlay(reroll_every_min=10.0))})
    _run(seasons.set_season(season="Christmas", source="spectra"))
    _settle(world)

    live = house.current_mode()
    assert world.fires[-1][0] == world.scenes["Fish"].id, "scene pool"
    assert world.fires[-1][1]["color_set_id"] == "eve", "colour pool"
    assert world.fires[-1][1]["origin"] == "house"
    assert len(world.fires) == fires_before + 1, "exactly ONE re-enter"
    plan = house.build_plan(live)
    assert plan.levels["dev-tv"] == pytest.approx(0.6), "fixture level"
    assert plan.caps["dev-tv"] == 10, "fixture cap"
    assert plan.levels["dev-crystal"] == pytest.approx(0.9), "his category hook kept"
    # motion_targets reads the same mode.fixtures list build_plan does; the
    # fake conductor's virtuals do not match this harness's device ids, so
    # the hook itself is what is asserted rather than its resolution.
    assert any(h.motion == 0.05 for h in live.fixtures), "his motion hook kept"
    assert house.hue_directive().looks[0][2] == HueLook(
        area="*", look="hold", kelvin=2200).mirek, "the Hue hold"
    assert live.flow.reroll_every_min == 10.0, "the flow number it set"
    assert live.flow.reroll_fade_s == 3.0, "the flow numbers it left alone"
    assert live.flow.intensity == 1.0

    # HIS LIBRARY IS UNTOUCHED
    stored = house_store.get_mode(mode.id)
    assert [p.scene_id for p in stored.scenes] == [world.scenes["Star"].id]
    assert [p.card_id for p in stored.color_sets] == ["calm"]
    assert stored.fixtures[0].level == 100.0 and stored.fixtures[0].fps == 20
    assert stored.flow.reroll_every_min == 3.0
    assert stored.hue[0].kelvin == 3400

    # and off again: back to exactly what he authored
    _run(seasons.set_season(clear=True, source="spectra"))
    _settle(world)
    back = house.current_mode()
    assert world.fires[-1][0] == world.scenes["Star"].id
    assert len(world.fires) == fires_before + 2
    assert house.build_plan(back).caps["dev-tv"] == 20
    assert back.flow.reroll_every_min == 3.0
    assert back.hue[0].kelvin == 3400


def test_a_fixture_hook_merges_by_target_and_leaves_the_others_alone(seasons_world):
    """The season gives a fixture a hook the mode does not name, without
    re-stating the hooks it does — how Evening and Dim get a holiday-strip
    hook they do not have today."""
    world = seasons_world
    from spectra.services import house, seasons
    mode = _standard(world)
    _run(house.set_mode(mode=mode.id, source="spectra"))
    _settle(world)
    _put(name="Christmas", modes={"Standard": ModeOverlay(fixtures=[
        FixtureHook(target=HouseTarget(kind="category", id="Singles"),
                    level=45.0, fps=8)])})
    _run(seasons.set_season(season="Christmas", source="spectra"))
    _settle(world)
    plan = house.build_plan(house.current_mode())
    assert plan.levels["dev-porch"] == pytest.approx(0.45), "the season's new hook"
    assert plan.caps["dev-porch"] == 8
    assert plan.levels["dev-tv"] == pytest.approx(1.0), "his own hook untouched"
    assert plan.caps["dev-tv"] == 20
    assert plan.levels["dev-crystal"] == pytest.approx(0.9)


def test_add_appends_to_his_pool_while_replace_swaps_it(seasons_world):
    world = seasons_world
    from spectra.services import house, seasons, seasons_store
    mode = _standard(world)
    _run(house.set_mode(mode=mode.id, source="spectra"))
    _settle(world)
    picks = [ScenePick(scene_id=world.scenes["Fish"].id)]
    season = _put(name="Christmas", modes={"Standard": ModeOverlay(
        scenes=picks, mix="add")})
    _run(seasons.set_season(season="Christmas", source="spectra"))
    assert [p.scene_id for p in house.current_mode().scenes] == \
        [world.scenes["Star"].id, world.scenes["Fish"].id]
    seasons_store.put_season(season.model_copy(update={"modes": {
        "Standard": ModeOverlay(scenes=picks, mix="replace")}}))
    assert [p.scene_id for p in house.current_mode().scenes] == \
        [world.scenes["Fish"].id]


# ═══ 3-5. what it must not touch ═══════════════════════════════════════════

def test_a_mode_the_season_does_not_name_is_untouched(seasons_world):
    world = seasons_world
    from spectra.services import house, seasons
    mode = _mode(world, "Night light",
                 scenes=[ScenePick(scene_id=world.scenes["Star"].id)],
                 color_sets=[ColorPick(card_id="calm")])
    _put(name="Christmas", modes={"Standard": ModeOverlay(
        color_sets=[ColorPick(card_id="eve")])})
    _run(seasons.set_season(season="Christmas", source="spectra"))
    _run(house.set_mode(mode=mode.id, source="spectra"))
    _settle(world)
    assert [p.card_id for p in house.current_mode().color_sets] == ["calm"]
    assert world.fires[-1][1]["color_set_id"] == "calm"
    assert seasons.overlaid_mode_names() == ["Standard"]


def test_the_forbidden_fields_never_move(seasons_world):
    world = seasons_world
    from spectra.services import house, seasons
    mode = _standard(world, music="calm", music_hue="room")
    _run(house.set_mode(mode=mode.id, source="spectra"))
    # Even a season whose stored overlay somehow carried these keys cannot
    # apply them: build_overlay never puts them in the update dict.
    _put(name="Christmas", modes={"Standard": ModeOverlay(
        color_sets=[ColorPick(card_id="eve")])})
    _run(seasons.set_season(season="Christmas", source="spectra"))
    live = house.current_mode()
    assert live.music == "calm" and live.music_hue == "room"
    assert live.ha_aliases == ["Daytime"]
    assert live.id == mode.id and live.name == "Standard"
    assert live.transitions.button_glide_s == mode.transitions.button_glide_s


def test_a_broken_season_library_rests_on_his_own_mode(seasons_world, monkeypatch):
    world = seasons_world
    from spectra import config as scfg
    from spectra.services import house, seasons
    mode = _standard(world)
    _run(house.set_mode(mode=mode.id, source="spectra"))
    _settle(world)
    scfg.SEASONS_FILE.write_text("{ not json at all")
    live = house.current_mode()
    assert [p.card_id for p in live.color_sets] == ["calm"], "fell back, no raise"
    assert seasons.stamp(live) == ""
    assert seasons.status()["season"] is None


def test_an_overlay_that_raises_is_caught(seasons_world, monkeypatch):
    world = seasons_world
    from spectra.services import house, seasons
    mode = _standard(world)
    _run(house.set_mode(mode=mode.id, source="spectra"))
    _put(name="Christmas", modes={"Standard": ModeOverlay(
        color_sets=[ColorPick(card_id="eve")])})
    _run(seasons.set_season(season="Christmas", source="spectra"))
    assert [p.card_id for p in house.current_mode().color_sets] == ["eve"]

    def boom(mode, overlay):
        raise RuntimeError("the overlay blew up")
    monkeypatch.setattr(seasons, "build_overlay", boom)
    assert [p.card_id for p in house.current_mode().color_sets] == ["calm"]


# ═══ 6. the boundary ═══════════════════════════════════════════════════════

def test_a_press_glides_over_the_button_glide_and_the_clock_over_its_own(
        seasons_world):
    world = seasons_world
    from spectra.services import house, house_store, seasons
    mode = _standard(world)
    _run(house.set_mode(mode=mode.id, source="spectra"))
    _settle(world)
    _put(name="Christmas", modes={"Standard": ModeOverlay(
        scenes=[ScenePick(scene_id=world.scenes["Fish"].id)])})

    _run(seasons.set_season(season="Christmas", source="spectra"))
    _settle(world)
    assert world.fires[-1][1]["transition_ms"] == \
        int(mode.transitions.button_glide_s * 1000)

    # the same flip, attributed to the date clock
    _run(seasons.set_season(clear=True, source="spectra"))
    _settle(world)
    st = house_store.state()
    st.season_source = "auto"
    house_store.save_state()
    assert seasons.boundary_glide_s(mode) == mode.transitions.clock_glide_s


def test_a_season_that_does_not_touch_the_showing_mode_costs_no_glide(
        seasons_world):
    world = seasons_world
    from spectra.services import house, seasons
    mode = _standard(world)
    _run(house.set_mode(mode=mode.id, source="spectra"))
    _settle(world)
    before = len(world.fires)
    _put(name="Halloween", modes={"Evening": ModeOverlay(
        color_sets=[ColorPick(card_id="eve")])})
    _run(seasons.set_season(season="Halloween", source="spectra"))
    _settle(world)
    assert len(world.fires) == before, "no re-enter for a mode it does not name"
    assert seasons.stamp(house.current_mode()) == ""


def test_an_empty_overlay_is_not_a_flip(seasons_world):
    world = seasons_world
    from spectra.services import house, seasons
    mode = _standard(world)
    _run(house.set_mode(mode=mode.id, source="spectra"))
    _settle(world)
    before = len(world.fires)
    _put(name="Christmas", modes={"Standard": ModeOverlay()})
    _run(seasons.set_season(season="Christmas", source="spectra"))
    _settle(world)
    assert len(world.fires) == before


def test_an_explicitly_emptied_scene_pool_is_not_empty_and_fires_nothing(
        seasons_world):
    """`scenes=[]` alone means the season shows nothing here — distinct
    from an overlay that never touches `scenes` at all
    (ModeOverlay.is_empty): it still owes its one re-enter, and the
    showing scene is kept rather than replaced."""
    world = seasons_world
    from spectra.services import house, seasons
    mode = _standard(world)
    _run(house.set_mode(mode=mode.id, source="spectra"))
    _settle(world)
    fires_before = len(world.fires)
    _put(name="Christmas", modes={"Standard": ModeOverlay(scenes=[])})
    _run(seasons.set_season(season="Christmas", source="spectra"))
    _settle(world)
    assert house._rt.reason == "season Christmas", "the flip still re-entered"
    assert len(world.fires) == fires_before, "an emptied pool fires no scene"
    assert house.current_mode().scenes == [], "the overlay's empty pool landed"
    assert seasons.stamp(house.current_mode()) != "", "it costs its one glide"
    assert seasons.overlaid_mode_names() == ["Standard"]


def test_an_emptied_pool_under_add_mix_is_empty_and_costs_no_glide(seasons_world):
    """Under `mix: "add"` an empty list appends nothing to the mode's own
    pool — the same no-op as leaving the field unset at all, unlike the
    `mix: "replace"` case above."""
    world = seasons_world
    from spectra.services import house, seasons
    mode = _standard(world)
    _run(house.set_mode(mode=mode.id, source="spectra"))
    _settle(world)
    before = len(world.fires)
    _put(name="Christmas", modes={"Standard": ModeOverlay(scenes=[], mix="add")})
    _run(seasons.set_season(season="Christmas", source="spectra"))
    _settle(world)
    assert len(world.fires) == before, "no re-enter for a no-op overlay"
    assert seasons.stamp(house.current_mode()) == "", "it costs no glide"
    assert seasons.overlaid_mode_names() == []


def test_an_explicitly_emptied_colour_pool_is_not_empty_and_lands_no_colour(
        seasons_world):
    """The same promise for `color_sets=[]` alone: the colour pool is
    suppressed, not merely left untouched, and the mode's own scene
    (unnamed by this overlay) keeps playing with no new fire."""
    world = seasons_world
    from spectra.services import house, seasons
    mode = _standard(world)
    _run(house.set_mode(mode=mode.id, source="spectra"))
    _settle(world)
    fires_before, applies_before = len(world.fires), len(world.applies)
    showing_card = world.state["active_set"]
    _put(name="Christmas", modes={"Standard": ModeOverlay(color_sets=[])})
    _run(seasons.set_season(season="Christmas", source="spectra"))
    _settle(world)
    assert house._rt.reason == "season Christmas", "the flip still re-entered"
    assert len(world.applies) == applies_before, "an emptied pool lands no colour"
    assert world.state["active_set"] == showing_card, "the showing colour is kept"
    assert len(world.fires) == fires_before, "the already-showing scene is kept"
    assert house.current_mode().color_sets == [], "the overlay's empty pool landed"
    assert seasons.stamp(house.current_mode()) != "", "it costs its one glide"
    assert seasons.overlaid_mode_names() == ["Standard"]


def test_editing_the_season_that_is_on_re_enters_once(seasons_world):
    world = seasons_world
    from spectra.services import house, seasons, seasons_store
    mode = _standard(world)
    _run(house.set_mode(mode=mode.id, source="spectra"))
    _settle(world)
    season = _put(name="Christmas", modes={"Standard": ModeOverlay(
        scenes=[ScenePick(scene_id=world.scenes["Fish"].id)])})
    _run(seasons.set_season(season="Christmas", source="spectra"))
    _settle(world)
    before = len(world.fires)
    seasons_store.put_season(season.model_copy(update={"modes": {
        "Standard": ModeOverlay(scenes=[ScenePick(
            scene_id=world.scenes["Noise"].id)])}}))
    _run(house.tick())
    _settle(world)
    assert world.fires[-1][0] == world.scenes["Noise"].id
    assert len(world.fires) == before + 1


def test_the_season_lands_at_the_music_hand_out_not_during_the_show(
        seasons_world):
    world = seasons_world
    from spectra.services import house, seasons
    mode = _standard(world, music="show",
                     scenes=[ScenePick(scene_id=world.scenes["Star"].id)])
    _run(house.set_mode(mode=mode.id, source="spectra"))
    _settle(world)
    world.state["playing"] = True
    _run(house.tick())
    assert house._rt.phase == house.PHASE_MUSIC
    before = len(world.fires)

    _put(name="Christmas", modes={"Standard": ModeOverlay(
        scenes=[ScenePick(scene_id=world.scenes["Fish"].id)])})
    _run(seasons.set_season(season="Christmas", source="spectra"))
    _run(house.tick())
    assert len(world.fires) == before, "nothing fires while the show has the room"

    world.state["playing"] = False
    _run(house.tick())
    world.clock.now += mode.transitions.music_debounce_s + 1
    _run(house.tick())
    assert world.fires[-1][0] == world.scenes["Fish"].id, "it lands at the hand-out"


# ═══ 7. the sleep clause ═══════════════════════════════════════════════════

def test_a_quiet_mode_records_the_flip_and_paints_nothing(seasons_world):
    """His Night light: ignores music, nothing about it ever moves."""
    world = seasons_world
    from spectra.services import house, seasons
    mode = _mode(world, "Night light", music="ignore",
                 scenes=[ScenePick(scene_id=world.scenes["Star"].id)],
                 color_sets=[ColorPick(card_id="calm")],
                 flow=HouseFlow(scene_every_min=0.0, journey_deg_per_min=0.0,
                                intensity=0.25))
    _run(house.set_mode(mode=mode.id, source="spectra"))
    _settle(world)
    before = len(world.fires)
    _put(name="Christmas", modes={"Night light": ModeOverlay(
        scenes=[ScenePick(scene_id=world.scenes["Fish"].id)])})
    _run(seasons.set_season(season="Christmas", source="spectra"))
    _settle(world)
    assert len(world.fires) == before, "nothing painted while the house sleeps"
    assert "never changes on its own" in (house._rt.season_deferred or "")
    assert "never changes on its own" in house.status_dict()["season"]["deferred"]

    # it lands at the next ordinary mode entry
    other = _standard(world)
    _run(house.set_mode(mode=other.id, source="spectra"))
    _settle(world)
    assert house._rt.season_deferred is None


def test_a_mode_that_switches_everything_off_paints_nothing_either(seasons_world):
    """His Away."""
    world = seasons_world
    from spectra.services import house, seasons
    mode = _mode(world, "Away", music="ignore",
                 scenes=[ScenePick(scene_id=world.scenes["Star"].id)],
                 color_sets=[ColorPick(card_id="calm")],
                 flow=HouseFlow(scene_every_min=5.0, journey_deg_per_min=10.0),
                 fixtures=[FixtureHook(target=HouseTarget(kind="everything"),
                                       off=True)])
    _run(house.set_mode(mode=mode.id, source="spectra"))
    _settle(world)
    before = len(world.fires)
    _put(name="Christmas", modes={"Away": ModeOverlay(
        scenes=[ScenePick(scene_id=world.scenes["Fish"].id)])})
    _run(seasons.set_season(season="Christmas", source="spectra"))
    _settle(world)
    assert len(world.fires) == before
    assert "switches every fixture off" in (house._rt.season_deferred or "")


def test_an_ordinary_resting_mode_is_not_quiet(seasons_world):
    world = seasons_world
    from spectra.services import house, seasons
    mode = _standard(world)
    _run(house.set_mode(mode=mode.id, source="spectra"))
    assert seasons.quiet_mode_reason(house.current_mode()) is None


# ═══ 8. who put it on ══════════════════════════════════════════════════════

def test_the_date_clock_puts_a_season_on_when_it_is_switched_on(seasons_world,
                                                                monkeypatch):
    world = seasons_world
    from spectra.services import house, house_store, seasons, seasons_store
    mode = _standard(world)
    _run(house.set_mode(mode=mode.id, source="spectra"))
    _settle(world)
    _put(name="Halloween", auto=True,
         windows=[SeasonWindow(start=DateAnchor(kind="fixed", month=10, day=1),
                               end=DateAnchor(kind="fixed", month=10, day=31))],
         modes={"Standard": ModeOverlay(
             scenes=[ScenePick(scene_id=world.scenes["Fish"].id)])})
    monkeypatch.setattr("spectra.services.season_clock.today_house",
                        lambda now=None: date(2027, 10, 15))
    assert _run(seasons.tick())["status"] == "clock_off"
    assert house_store.state().season_id is None

    seasons_store.set_auto_enabled(True)
    _run(house.tick())
    _settle(world)
    st = house_store.state()
    assert st.season_source == "auto" and st.season_manual is False
    assert seasons.active_name() == "Halloween"
    assert world.fires[-1][0] == world.scenes["Fish"].id


def test_a_persons_pick_holds_until_the_clocks_answer_changes(seasons_world,
                                                              monkeypatch):
    world = seasons_world
    from spectra.services import house, house_store, seasons, seasons_store
    mode = _standard(world)
    _run(house.set_mode(mode=mode.id, source="spectra"))
    _settle(world)
    _put(name="Halloween", auto=True,
         windows=[SeasonWindow(start=DateAnchor(kind="fixed", month=10, day=1),
                               end=DateAnchor(kind="fixed", month=10, day=31))],
         modes={"Standard": ModeOverlay(
             scenes=[ScenePick(scene_id=world.scenes["Fish"].id)])})
    seasons_store.set_auto_enabled(True)
    day = {"d": date(2027, 10, 15)}
    monkeypatch.setattr("spectra.services.season_clock.today_house",
                        lambda now=None: day["d"])
    _run(house.tick())
    assert seasons.active_name() == "Halloween"

    # he turns it off mid-October: his pick stands while the clock still says
    # Halloween, however many ticks pass
    _run(seasons.set_season(clear=True, source="spectra"))
    assert house_store.state().season_manual is True
    for _ in range(5):
        _run(house.tick())
    assert house_store.state().season_id is None
    assert _run(seasons.tick())["status"] == "held_manual"

    # November: the clock's answer differs from the one his pick recorded, so
    # the dates govern again
    day["d"] = date(2027, 11, 15)
    _run(house.tick())
    assert house_store.state().season_manual is False
    assert house_store.state().season_id is None       # the clock says none too


def test_with_the_clock_off_a_pick_simply_stands(seasons_world):
    world = seasons_world
    from spectra.services import house, house_store, seasons
    mode = _standard(world)
    _run(house.set_mode(mode=mode.id, source="spectra"))
    _put(name="Winter", auto=False, modes={"Standard": ModeOverlay(
        color_sets=[ColorPick(card_id="eve")])})
    _run(seasons.set_season(season="Winter", source="ha"))
    for _ in range(5):
        _run(house.tick())
    assert seasons.active_name() == "Winter"
    assert house_store.state().season_source == "ha"


def test_turning_the_clock_off_leaves_the_season_where_it_is(seasons_world,
                                                             monkeypatch):
    world = seasons_world
    from spectra.services import house, seasons, seasons_store
    mode = _standard(world)
    _run(house.set_mode(mode=mode.id, source="spectra"))
    _put(name="Halloween", auto=True,
         windows=[SeasonWindow(start=DateAnchor(kind="fixed", month=10, day=1),
                               end=DateAnchor(kind="fixed", month=10, day=31))],
         modes={"Standard": ModeOverlay(color_sets=[ColorPick(card_id="eve")])})
    monkeypatch.setattr("spectra.services.season_clock.today_house",
                        lambda now=None: date(2027, 10, 15))
    seasons_store.set_auto_enabled(True)
    _run(house.tick())
    assert seasons.active_name() == "Halloween"
    _run(seasons.set_auto_enabled(False))
    for _ in range(3):
        _run(house.tick())
    assert seasons.active_name() == "Halloween", \
        "a switch labelled automatic dates must not change the room"


def test_an_unknown_season_name_is_refused_not_guessed(seasons_world):
    from spectra.services import seasons
    _put(name="Christmas")
    res = _run(seasons.set_season(season="Chrismas"))
    assert res["status"] == "unknown_season"
    assert res["known_seasons"] == ["Christmas"]
    assert seasons.active_name() is None


def test_the_same_season_again_is_a_no_op_so_ha_can_heartbeat(seasons_world):
    world = seasons_world
    from spectra.services import house, seasons
    mode = _standard(world)
    _run(house.set_mode(mode=mode.id, source="spectra"))
    _settle(world)
    _put(name="Winter", modes={"Standard": ModeOverlay(
        color_sets=[ColorPick(card_id="eve")])})
    assert _run(seasons.set_season(season="Winter", source="ha"))["status"] == "applied"
    _settle(world)
    before = len(world.fires)
    for _ in range(3):
        assert _run(seasons.set_season(season="Winter",
                                       source="ha"))["status"] == "unchanged"
    _settle(world)
    assert len(world.fires) == before


# ═══ the status ════════════════════════════════════════════════════════════

def test_the_status_says_which_season_on_which_modes_and_what_is_next(
        seasons_world, monkeypatch):
    world = seasons_world
    from spectra.services import house, seasons, seasons_store
    mode = _standard(world)
    _run(house.set_mode(mode=mode.id, source="spectra"))
    _put(name="Halloween", auto=True,
         windows=[SeasonWindow(start=DateAnchor(kind="fixed", month=10, day=1),
                               end=DateAnchor(kind="fixed", month=10, day=31))],
         modes={"Standard": ModeOverlay(color_sets=[ColorPick(card_id="eve")]),
                "Evening": ModeOverlay()})
    monkeypatch.setattr("spectra.services.season_clock.today_house",
                        lambda now=None: date(2027, 10, 15))
    seasons_store.set_auto_enabled(True)
    _run(house.tick())
    st = seasons.status()
    assert st["season"]["name"] == "Halloween"
    assert st["source"] == "auto" and st["manual"] is False
    assert st["window"] == "1 Oct → 31 Oct"
    assert st["clock_season"] == "Halloween"
    assert st["next_change"] == "2027-11-01" and st["next_change_season"] is None
    assert st["overlaid_modes"] == ["Standard"], "the empty Evening overlay is not one"
    assert st["auto_enabled"] is True and st["count"] == 1
    assert house.status_dict()["season"]["season"]["name"] == "Halloween"


def test_a_season_with_no_dates_says_so_in_the_status(seasons_world):
    from spectra.services import seasons
    _put(name="Winter", auto=False)
    _run(seasons.set_season(season="Winter", source="ha"))
    st = seasons.status()
    assert st["window"] == "no dates — turned on by hand or by Home Assistant"
    assert st["source"] == "ha"
    rows = {r["name"]: r for r in seasons.summary()}
    assert rows["Winter"]["active"] is True
    assert rows["Winter"]["in_window"] is False
    assert rows["Winter"]["windows"] == []


def test_the_summary_resolves_each_window_to_real_dates(seasons_world):
    from spectra.services import seasons
    _put(name="Christmas", auto=True,
         windows=[SeasonWindow(start=DateAnchor(**THANKSGIVING, offset_days=1),
                               end=DateAnchor(kind="fixed", month=1, day=6))])
    rows = {r["name"]: r for r in seasons.summary(date(2026, 12, 1))}
    assert rows["Christmas"]["windows"] == ["27 Nov → 6 Jan"]
    assert rows["Christmas"]["in_window"] is True
