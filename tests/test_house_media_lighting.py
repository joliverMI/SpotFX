"""THE MEDIA LIGHTING FLAG (the Admiral, 2026-11-30, routed through River):
one button on his Home Assistant media dashboard that ARMS every automatic
lighting change media and music make.

  "i want a button on my media dashboard that toggles 'media lighting'.
   When it's on, the automatic lighting changes with media, including when
   music plays on serenity, run as they do now ... When it's toggled off,
   none of these change automatically."

The proofs, in his own order:

  1. THE FLAG ITSELF — default ON before Home Assistant has ever reported
     (so the endpoint shipping changes nothing); POST stores it; it survives
     a restart; GET, /house/mode and /house/heartbeat all show it; a repeat
     is a no-op.
  2. OFF, MEDIA PLAYING — no TV / TV paused mode, the clock mode stays, and
     every fixture keeps its clock look.
  3. OFF, THE TV STRIP IS STILL LENT — `tv_music` false, or a source
     playing, still hands the strip to Hyperion, exactly as today.
  4. OFF, MUSIC ON SERENITY — every mode reads as music "ignore" /
     music_hue "hold": no hand-in, nothing music-driven fires, Hue holds
     the mode's own look, and his stored policy is untouched.
  5. ON — byte-for-byte today's behaviour: the TV mode overlays, the show
     takes the room, and a mode's own "ignore" (Night light, Away) still
     ignores music.
  6. FLIPPING IT LIVE — OFF leaves the TV mode / the music takeover and
     glides back to the clock mode over the 5 s he asked for; ON enters the
     TV mode or hands the room to the music at once.
  7. PARTY MODE's precedence is untouched (Home Assistant stops sending
     media reports while Party is on, so the flag never meets it).

  8. THE DEPLOY-TIME DATA HALF — Evening's music Hue hold -> room, and
     nothing else: scripts/migrate_media_lighting_modes.py.
  9. PULLING THE FLAG BACK FROM HOME ASSISTANT at startup (the Admiral,
     2026-11-30, after the deploy): a report HA sends while SPECTRA is down
     is never lost, and HA being unreachable or the entity missing never
     guesses — the stored flag stands.
"""
from __future__ import annotations

import json
import socket
from pathlib import Path

import pytest

from spectra.models.house_mode import FixtureHook, HouseTarget, HueLook

# The resting layer's own harness: a temp store, a fake conductor/fire/apply
# behind house.deps, the gate held open, resolve_target mapped to three
# fixtures. Imported rather than copied so this suite can never drift from
# what the engine's own suite proves.
from tests.test_house_lighting import _mode, _run, _settle, world  # noqa: F401

MATRIX = HouseTarget(kind="category", id="Matrix")


def _tv_modes(world):
    """His clock mode plus the two the media centre answers to."""
    clock = _mode(world, "Evening", ha_aliases=["Evening"],
                  fixtures=[FixtureHook(target=MATRIX, level=40.0)],
                  hue=[HueLook(area="*", kelvin=2000)], music="show", music_hue="room")
    tv = _mode(world, "TV", ha_aliases=["TV"],
               fixtures=[FixtureHook(target=MATRIX, level=10.0)],
               hue=[HueLook(area="*", look="off")], music="ignore", music_hue="hold")
    paused = _mode(world, "TV paused", ha_aliases=["TV paused"],
                   fixtures=[FixtureHook(target=MATRIX, level=20.0)],
                   music="ignore", music_hue="hold")
    return clock, tv, paused


def _levels(world):
    """The base levels last pushed for the Matrix fixture."""
    from spectra.services import show_output
    return show_output.base_snapshot()["levels"].get("dev-crystal")


# ═══ 1. the flag itself ════════════════════════════════════════════════════

def test_the_flag_defaults_on_before_home_assistant_has_ever_reported(world):
    from spectra.services import house, house_store
    assert house_store.state().media_lighting is None, "nothing stored yet"
    assert house.media_lighting() is True, "never reported reads as ON — today's behaviour"
    status = house.media_lighting_status()
    assert status == {"on": True, "reported": False, "since_ms": None, "source": None}


def test_reporting_it_stores_the_flag_and_who_said_so(world):
    from spectra.services import house, house_store
    _tv_modes(world)
    out = _run(house.set_media_lighting(False, source="ha"))
    assert out["media_lighting"]["on"] is False
    assert out["media_lighting"]["reported"] is True
    assert out["media_lighting"]["source"] == "ha"
    assert out["media_lighting"]["since_ms"] is not None
    assert house_store.state().media_lighting is False
    assert house.media_lighting() is False


def test_the_flag_survives_a_restart(world):
    from spectra.services import house, house_store
    _run(house.set_media_lighting(False, source="ha"))
    house_store.reset_memory()                 # re-read from disk, as a restart does
    assert house_store.state().media_lighting is False
    assert house.media_lighting() is False


def test_reporting_the_same_value_again_is_a_no_op(world):
    from spectra.services import house
    _tv_modes(world)
    _run(house.set_mode(mode="Evening", source="ha"))
    assert _run(house.set_media_lighting(False))["status"] != "unchanged"
    again = _run(house.set_media_lighting(False))
    assert again["status"] == "unchanged", "HA re-reports at every start — a cheap heartbeat"


def test_the_first_report_of_on_is_recorded_even_though_it_changes_nothing(world):
    from spectra.services import house, house_store
    out = _run(house.set_media_lighting(True, source="ha"))
    assert out["status"] in ("applied", "recorded"), "stored, not swallowed as unchanged"
    assert house_store.state().media_lighting is True, "the default was None, not True"


def test_the_status_and_the_heartbeat_both_show_it(world, monkeypatch):
    from fx import light_ownership
    from spectra.services import engine, house
    from spectra.services.live_host import live
    clock, _tv, _paused = _tv_modes(world)
    _run(house.set_mode(mode="Evening", source="ha"))
    assert house.status()["media_lighting"] == {
        "on": True, "reported": False, "since_ms": None, "source": None}
    _run(house.set_media_lighting(False, source="ha"))
    assert house.status()["media_lighting"]["on"] is False

    monkeypatch.setattr(light_ownership, "load",
                        lambda: type("R", (), {"owner": light_ownership.SPECTRA})())
    monkeypatch.setattr(live, "host", object())
    monkeypatch.setattr(engine.executor, "mode", "facade", raising=False)
    hb = house.heartbeat()
    assert hb["media_lighting"] is False, "one plain word for HA's fallback poll"
    _run(house.set_media_lighting(True, source="ha"))
    assert house.heartbeat()["media_lighting"] is True


# ═══ 2. off, media playing ═════════════════════════════════════════════════

def test_off_a_playing_source_never_enters_the_tv_mode(world):
    from spectra.services import house
    clock, tv, _paused = _tv_modes(world)
    _run(house.set_mode(mode="Evening", source="ha"))
    _settle(world)
    _run(house.set_media_lighting(False, source="ha"))
    out = _run(house.set_media(source="roku", state="playing"))
    assert house.media_active() is True, "the fact is still recorded"
    assert house.media_mode() is None, "but it selects no mode"
    assert house.current_mode().id == clock.id
    assert out["lighting"]["media"]["mode"] is None
    assert out["lighting"]["mode"]["name"] == "Evening"


def test_off_a_paused_source_never_enters_the_tv_paused_mode(world):
    from spectra.services import house
    clock, _tv, _paused = _tv_modes(world)
    _run(house.set_mode(mode="Evening", source="ha"))
    _run(house.set_media_lighting(False, source="ha"))
    _run(house.set_media(source="roku", state="paused"))
    assert house.current_mode().id == clock.id


def test_off_every_fixture_keeps_its_clock_look(world):
    from spectra.services import house
    _tv_modes(world)
    _run(house.set_mode(mode="Evening", source="ha"))
    _settle(world)
    assert _levels(world) == pytest.approx(0.40), "Evening's own level"
    _run(house.set_media_lighting(False, source="ha"))
    _run(house.set_media(source="roku", state="playing"))
    _settle(world)
    assert _levels(world) == pytest.approx(0.40), "not TV's 0.10 — the clock look stays"


def test_off_the_hue_look_stays_the_clock_modes_own(world):
    from spectra.services import house
    _tv_modes(world)
    _run(house.set_mode(mode="Evening", source="ha"))
    _run(house.set_media_lighting(False, source="ha"))
    _run(house.set_media(source="roku", state="playing"))
    directive = house.hue_directive()
    assert directive is not None and directive.mode_name == "Evening"
    assert directive.looks[0][2] is not None, "Evening's 2000 K, not TV's off"


# ═══ 3. off, the TV strip is still lent ════════════════════════════════════

@pytest.fixture
def tv_strip(monkeypatch):
    """His TV strip, without a live host to resolve it off."""
    from spectra.services import house_fixtures
    monkeypatch.setattr(house_fixtures, "tv_strip_ids", lambda: ["tv-backlight"])
    return "tv-backlight"


def test_off_tv_music_false_still_lends_the_strip_to_hyperion(world, tv_strip):
    from spectra.services import house, house_fixtures, house_store
    _tv_modes(world)
    _run(house.set_mode(mode="Evening", source="ha"))
    _run(house.set_media_lighting(False, source="ha"))
    house_store.state().tv_music = False
    assert "Hyperion" in house_fixtures.lend_reasons()[tv_strip]


def test_off_a_playing_source_still_lends_the_strip_to_hyperion(world, tv_strip):
    from spectra.services import house, house_fixtures
    _tv_modes(world)
    _run(house.set_mode(mode="Evening", source="ha"))
    _run(house.set_media_lighting(False, source="ha"))
    _run(house.set_media(source="roku", state="playing"))
    assert "roku" in house_fixtures.lend_reasons()[tv_strip], (
        "the strip's loan reads media_active() and tv_music, never the flag")
    assert house.media_mode() is None, "the strip is lent with no TV mode at all"


# ═══ 4. off, music on Serenity ═════════════════════════════════════════════

def test_off_music_never_takes_the_room(world):
    from spectra.services import house
    _tv_modes(world)
    _run(house.set_mode(mode="Evening", source="ha"))
    _settle(world)
    _run(house.set_media_lighting(False, source="ha"))
    world.state["playing"] = True
    _run(house.tick())
    assert house.status()["phase"] == "resting", "no hand-in while the flag is down"
    assert _levels(world) == pytest.approx(0.40)


def test_off_every_mode_reads_as_ignore_and_hold(world):
    from spectra.services import house
    clock, _tv, _paused = _tv_modes(world)
    _run(house.set_mode(mode="Evening", source="ha"))
    _run(house.set_media_lighting(False, source="ha"))
    assert house.effective_music(clock) == "ignore"
    assert house.effective_music_hue(clock) == "hold"
    assert clock.music == "show" and clock.music_hue == "room", "his data is untouched"


def test_off_nothing_music_driven_fires_and_the_scene_is_held(world):
    from spectra.services import house
    _tv_modes(world)
    _run(house.set_mode(mode="Evening", source="ha"))
    _run(house.set_media_lighting(False, source="ha"))
    world.state["playing"] = True
    _run(house.tick())
    assert house.response_deferral() == (
        "media lighting is off — music changes nothing automatically")
    assert "media lighting is off" in (house.scene_deferral() or "")


def test_off_the_hue_look_is_held_through_music(world):
    from spectra.services import house
    _tv_modes(world)
    _run(house.set_mode(mode="Evening", source="ha"))
    _run(house.set_media_lighting(False, source="ha"))
    world.state["playing"] = True
    _run(house.tick())
    directive = house.hue_directive()
    assert directive is not None and directive.holds_any, (
        "music_hue 'room' would release Hue to the room toggle; off it holds")


def test_off_the_held_hue_areas_still_come_up_frozen_on_a_take(world):
    """take_frozen_areas names a mode's held areas to fx/hue_freeze BEFORE a
    take brings the stack up. music_hue "room" under music empties that list
    (Hue is about to follow the show); with the flag down it must not."""
    from spectra.services import house
    _mode(world, "Evening", ha_aliases=["Evening"],
          hue=[HueLook(area="hue-lights", kelvin=2000)], music="show", music_hue="room")
    _run(house.set_mode(mode="Evening", source="ha"))
    world.state["playing"] = True
    _run(house.tick())
    assert house.take_frozen_areas() == [], "armed: Hue is about to follow the show"
    _run(house.set_media_lighting(False, source="ha"))
    assert house.take_frozen_areas() == ["hue-lights"], "disarmed: the hold stands"


def test_off_the_status_names_the_effective_policy_and_his_own(world):
    from spectra.services import house
    _tv_modes(world)
    _run(house.set_mode(mode="Evening", source="ha"))
    _run(house.set_media_lighting(False, source="ha"))
    music = house.status()["music"]
    assert music["policy"] == "ignore" and music["hue"] == "hold"
    assert music["mode_policy"] == "show" and music["mode_hue"] == "room"


# ═══ 5. on — exactly today's behaviour ═════════════════════════════════════

def test_on_a_playing_source_enters_the_tv_mode(world):
    from spectra.services import house
    _clock, tv, _paused = _tv_modes(world)
    _run(house.set_mode(mode="Evening", source="ha"))
    _run(house.set_media_lighting(True, source="ha"))
    _run(house.set_media(source="roku", state="playing"))
    _settle(world)
    assert house.current_mode().id == tv.id
    assert _levels(world) == pytest.approx(0.10), "TV's own level"


def test_on_a_paused_source_enters_the_tv_paused_mode(world):
    from spectra.services import house
    _clock, _tv, paused = _tv_modes(world)
    _run(house.set_mode(mode="Evening", source="ha"))
    _run(house.set_media(source="roku", state="paused"))
    assert house.current_mode().id == paused.id


def test_on_music_takes_the_room_under_a_show_mode(world):
    from spectra.services import house
    _tv_modes(world)
    _run(house.set_mode(mode="Evening", source="ha"))
    _settle(world)
    world.state["playing"] = True
    _run(house.tick())
    assert house.status()["phase"] == "music"
    assert house.response_deferral() is None


def test_on_night_light_and_away_still_ignore_music(world):
    from spectra.services import house
    _mode(world, "Night light", ha_aliases=["Bedtime"], music="ignore", music_hue="hold")
    _run(house.set_mode(mode="Night light", source="ha"))
    _run(house.set_media_lighting(True, source="ha"))
    world.state["playing"] = True
    _run(house.tick())
    assert house.status()["phase"] == "resting"
    assert house.response_deferral() == "house mode 'Night light' ignores music"


# ═══ 6. flipping it live ═══════════════════════════════════════════════════

def test_flipping_off_during_a_film_glides_back_to_the_clock_mode_over_5_s(world):
    from spectra.services import house, house_store
    clock, tv, _paused = _tv_modes(world)
    _run(house.set_mode(mode="Evening", source="ha"))
    _run(house.set_media(source="roku", state="playing"))
    _settle(world)
    assert house.current_mode().id == tv.id and _levels(world) == pytest.approx(0.10)
    out = _run(house.set_media_lighting(False, source="ha"))
    assert out["status"] == "applied"
    assert house_store.state().glide_s == house.MEDIA_LIGHTING_OFF_GLIDE_S == 5.0
    assert house.current_mode().id == clock.id
    _settle(world)
    assert _levels(world) == pytest.approx(0.40), "back to Evening's own look"


def test_flipping_off_during_music_hands_the_room_back_over_5_s(world):
    from spectra.services import house, house_store
    _tv_modes(world)
    _run(house.set_mode(mode="Evening", source="ha"))
    _settle(world)
    world.state["playing"] = True
    _run(house.tick())
    assert house.status()["phase"] == "music"
    out = _run(house.set_media_lighting(False, source="ha"))
    assert out["status"] == "applied", "the room moved even though the mode id did not"
    assert house_store.state().glide_s == 5.0
    assert house.status()["phase"] == "resting"
    _settle(world)
    assert _levels(world) == pytest.approx(0.40)


def test_flipping_on_during_a_film_enters_the_tv_mode_at_once(world):
    from spectra.services import house
    _clock, tv, _paused = _tv_modes(world)
    _run(house.set_media_lighting(False, source="ha"))
    _run(house.set_mode(mode="Evening", source="ha"))
    _run(house.set_media(source="roku", state="playing"))
    _settle(world)
    assert _levels(world) == pytest.approx(0.40)
    out = _run(house.set_media_lighting(True, source="ha"))
    assert out["status"] == "applied"
    assert house.current_mode().id == tv.id
    _settle(world)
    assert _levels(world) == pytest.approx(0.10), "the media lighting applies right away"


def test_flipping_on_during_music_hands_the_room_to_the_show_at_once(world):
    from spectra.services import house
    _tv_modes(world)
    _run(house.set_media_lighting(False, source="ha"))
    _run(house.set_mode(mode="Evening", source="ha"))
    _settle(world)
    world.state["playing"] = True
    _run(house.tick())
    assert house.status()["phase"] == "resting"
    out = _run(house.set_media_lighting(True, source="ha"))
    assert out["status"] == "applied"
    assert house.status()["phase"] == "music"


def test_flipping_it_with_nothing_playing_moves_nothing(world):
    from spectra.services import house
    _tv_modes(world)
    _run(house.set_mode(mode="Evening", source="ha"))
    _settle(world)
    out = _run(house.set_media_lighting(False, source="ha"))
    assert out["status"] == "recorded" and "nothing moved" in out["note"]
    assert house.status()["phase"] == "resting"
    assert _levels(world) == pytest.approx(0.40)


# ═══ 7. party mode's precedence ════════════════════════════════════════════

def test_party_answers_to_standard_whatever_the_flag_says(world):
    """HA maps Party onto Standard and stops sending media reports while
    Party is on (scripts/seed_house_lighting.py's own mapping), so the flag
    never meets it: the word still reaches the same mode either way."""
    from spectra.services import house
    standard = _mode(world, "Standard", ha_aliases=["Daytime", "Party"])
    _run(house.set_media_lighting(False, source="ha"))
    out = _run(house.set_mode(ha_mode="Party", source="ha"))
    assert out["lighting"]["mode"]["id"] == standard.id
    _run(house.set_media_lighting(True, source="ha"))
    assert house.current_mode().id == standard.id


# ═══ the wire ══════════════════════════════════════════════════════════════

@pytest.fixture
def client(world):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from spectra.api import house as house_api
    app = FastAPI()
    app.include_router(house_api.router)
    return TestClient(app)


def test_the_endpoint_is_the_one_home_assistant_posts_to(client, world):
    from spectra.services import house
    _tv_modes(world)
    _run(house.set_mode(mode="Evening", source="ha"))
    body = client.get("/api/house/media-lighting").json()
    assert body["media_lighting"] == {"on": True, "reported": False,
                                      "since_ms": None, "source": None}
    res = client.post("/api/house/media-lighting", json={"on": False, "source": "ha"})
    assert res.status_code == 200
    assert res.json()["media_lighting"]["on"] is False
    assert client.get("/api/house/media-lighting").json()["media_lighting"]["on"] is False
    assert client.get("/api/house/mode").json()["media_lighting"]["on"] is False
    # PUT is accepted too, like every other seam route
    assert client.put("/api/house/media-lighting",
                      json={"on": True, "source": "ha"}).status_code == 200
    assert client.get("/api/house/media-lighting").json()["media_lighting"]["on"] is True


def test_a_body_with_no_on_is_refused(client):
    assert client.post("/api/house/media-lighting", json={"source": "ha"}).status_code == 422


# ═══ 9. pulling the flag back from Home Assistant ══════════════════════════
#
# The hole the R18 deploy showed (the Admiral, 2026-11-30): HA POSTs the
# flag on every change and at her own start, so a report she sends while
# SPECTRA is DOWN is lost. At the deploy she had already said OFF before the
# endpoint existed, and SPECTRA came up on the never-reported default, ON.
# `house.pull_media_lighting()` reads input_boolean.media_lighting back as
# SPECTRA comes up. NO NETWORK HERE: httpx.MockTransport stands in for Home
# Assistant exactly as tests/test_ha_client.py does.


@pytest.fixture
def ha(monkeypatch):
    """Home Assistant configured, with no real URL anywhere near a socket."""
    monkeypatch.setenv("SPECTRA_HA_URL", "http://ha.invalid:8123")
    monkeypatch.setenv("SPECTRA_HA_TOKEN", "not-the-real-one")
    yield


def _ha_client(handler):
    import httpx
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def _state(value, *, code=200, seen=None):
    """A handler answering /api/states/<entity> with HA's own shape."""
    import httpx

    def handler(request):
        if seen is not None:
            seen["url"] = str(request.url)
            seen["method"] = request.method
            seen["auth"] = request.headers.get("authorization")
        if code != 200:
            return httpx.Response(code, json={"message": "Entity not found."})
        return httpx.Response(200, json={"entity_id": "input_boolean.media_lighting",
                                         "state": value, "attributes": {}})
    return handler


def _pull(handler):
    from spectra.services import house
    return _run(house.pull_media_lighting(client=_ha_client(handler)))


def test_the_pull_reads_the_one_entity_the_button_lives_in(world, ha):
    seen = {}
    out = _pull(_state("on", seen=seen))
    assert out["status"] == "adopted"
    assert seen["url"] == ("http://ha.invalid:8123/api/states/"
                           "input_boolean.media_lighting")
    assert seen["method"] == "GET", "READ ONLY — the pull never writes to HA"
    assert seen["auth"] == "Bearer not-the-real-one", "the existing HA credentials"


def test_the_pull_adopts_on(world, ha):
    from spectra.services import house, house_store
    out = _pull(_state("on"))
    assert out == {"status": "adopted", "on": True, "set": out["set"],
                   "detail": out["detail"], "media_lighting": out["media_lighting"]}
    assert house.media_lighting() is True
    st = house_store.state()
    assert st.media_lighting is True, "persisted exactly as a POST would"
    assert st.media_lighting_source == "ha-pull", "where it came from is recorded"
    assert house.media_lighting_status()["reported"] is True


def test_the_pull_adopts_off_so_a_report_sent_while_spectra_was_down_is_not_lost(world, ha):
    """The deploy's own case: HA said OFF before the endpoint existed."""
    from spectra.services import house, house_store
    assert house_store.state().media_lighting is None, "nothing was ever reported"
    assert house.media_lighting() is True, "the never-reported default"
    out = _pull(_state("off"))
    assert out["status"] == "adopted" and out["on"] is False
    assert house.media_lighting() is False, "HA's answer wins over the default"
    assert house_store.state().media_lighting_source == "ha-pull"


def test_the_pull_overrides_a_stale_persisted_value(world, ha):
    """HA is where the button lives, so her answer wins over what we kept."""
    from spectra.services import house
    _run(house.set_media_lighting(True, source="ha"))
    assert house.media_lighting() is True
    assert _pull(_state("off"))["on"] is False
    assert house.media_lighting() is False


def test_the_pull_survives_a_restart_as_a_post_does(world, ha):
    from spectra.services import house, house_store
    _pull(_state("off"))
    house_store.reset_memory()           # re-read from disk, as a restart does
    assert house.media_lighting() is False, "it is in house_state.json"
    assert house_store.state().media_lighting_source == "ha-pull"


def test_home_assistant_down_keeps_the_stored_value_and_never_raises(world, ha):
    from spectra.services import house

    def boom(request):
        raise RuntimeError("no route to host")

    out = _pull(boom)
    assert out["status"] == "unreachable"
    assert house.media_lighting() is True, "the stored flag (default ON) stands"
    assert house.media_lighting_status()["reported"] is False, "nothing was adopted"


def test_home_assistant_down_after_a_post_keeps_HIS_value(world, ha):
    from spectra.services import house

    def boom(request):
        raise RuntimeError("no route to host")

    _run(house.set_media_lighting(False, source="ha"))
    assert _pull(boom)["status"] == "unreachable"
    assert house.media_lighting() is False, "the persisted OFF is not lost"
    assert house.media_lighting_status()["source"] == "ha"


def test_a_missing_entity_keeps_the_stored_value(world, ha):
    from spectra.services import house
    out = _pull(_state(None, code=404))
    assert out["status"] == "missing"
    assert house.media_lighting() is True
    assert house.media_lighting_status()["reported"] is False


def test_an_unreadable_state_is_never_guessed_at(world, ha):
    from spectra.services import house
    out = _pull(_state("unavailable"))
    assert out["status"] == "unreadable", "'unavailable' is neither on nor off"
    assert house.media_lighting() is True
    assert house.media_lighting_status()["reported"] is False


def test_an_unconfigured_host_pulls_nothing_at_all(world, monkeypatch):
    """`ha_client`'s own shipped state: no SPECTRA_HA_URL, no socket."""
    from spectra.services import house
    monkeypatch.delenv("SPECTRA_HA_URL", raising=False)
    out = _run(house.pull_media_lighting())
    assert out["status"] == "unconfigured"
    assert house.media_lighting() is True
    assert house.media_lighting_status()["reported"] is False


def test_a_post_after_the_pull_still_wins(client, world, ha):
    from spectra.services import house
    assert _pull(_state("off"))["on"] is False
    res = client.post("/api/house/media-lighting", json={"on": True, "source": "ha"})
    assert res.status_code == 200
    assert res.json()["media_lighting"]["on"] is True
    assert res.json()["media_lighting"]["source"] == "ha"
    assert house.media_lighting() is True


def test_the_pull_applies_at_once_like_a_post_does(world, ha):
    """OFF pulled at startup leaves a TV overlay the same way a POST does."""
    from spectra.services import house
    clock, tv, _paused = _tv_modes(world)
    _run(house.set_mode(mode="Evening", source="ha"))
    _run(house.set_media(source="roku", state="playing"))
    _settle(world)
    assert house.current_mode().name == "TV"
    _pull(_state("off"))
    _settle(world)
    assert house.current_mode().name == "Evening", "back to the clock mode"
    assert house.media_mode() is None


def test_the_retry_lane_tries_again_only_while_home_assistant_is_unreachable(
        world, monkeypatch):
    """The "on reconnect" half: `ha_client` holds no connection to reconnect,
    so the lane simply asks again until she answers, then stops."""
    from spectra.services import house
    monkeypatch.setattr(house, "MEDIA_LIGHTING_PULL_RETRY_S", 0.0)
    answers = [{"status": "unreachable"}, {"status": "unreachable"},
               {"status": "adopted", "on": False}]
    calls = []

    async def fake_pull(**kw):
        calls.append(1)
        return answers[len(calls) - 1]

    monkeypatch.setattr(house, "pull_media_lighting", fake_pull)
    _run(house.run_media_lighting_pull_supervised())
    assert len(calls) == 3, "it stopped the moment she answered"


@pytest.mark.parametrize("status", ["adopted", "unconfigured", "missing", "unreadable"])
def test_the_retry_lane_stops_on_every_other_outcome(world, monkeypatch, status):
    from spectra.services import house
    monkeypatch.setattr(house, "MEDIA_LIGHTING_PULL_RETRY_S", 0.0)
    calls = []

    async def fake_pull(**kw):
        calls.append(1)
        return {"status": status}

    monkeypatch.setattr(house, "pull_media_lighting", fake_pull)
    _run(house.run_media_lighting_pull_supervised())
    assert len(calls) == 1, f"{status} does not get better by asking again"


def test_the_retry_lane_never_lets_one_failure_take_spectra_down(world, monkeypatch):
    from spectra.services import house
    monkeypatch.setattr(house, "MEDIA_LIGHTING_PULL_RETRY_S", 0.0)

    async def boom(**kw):
        raise RuntimeError("something else entirely")

    monkeypatch.setattr(house, "pull_media_lighting", boom)
    _run(house.run_media_lighting_pull_supervised())      # returns, does not raise


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_spectra_starts_the_pull_lane(tmp_path, monkeypatch):
    """The real lifespan, not its text: a task named
    spectra-media-lighting-pull actually runs the lane while SPECTRA is up,
    and is gone — cancelled with the rest — on the way down. No ownership
    record means spot-effects owns (the shipped default), so resume_own_room
    no-ops; the bridge urls are still redirected off any live port before
    engine.start() runs, same as the other real-lifespan specs."""
    import asyncio

    from fx import headless, light_ownership as lo
    import spectra.app as spectra_app
    from spectra.services import engine, house

    monkeypatch.setattr(lo, "OWNERSHIP_FILE", tmp_path / "ownership.json")
    headless.silence_audio()
    config_dir = tmp_path / "fx-live"
    headless.write_headless_config(str(config_dir))
    dead = _free_port()
    monkeypatch.setattr(engine.bridge, "ws_url", f"ws://127.0.0.1:{dead}/ws")
    monkeypatch.setattr(engine.bridge, "http_url", f"http://127.0.0.1:{dead}")

    calls = []

    async def fake_pull(**kw):
        calls.append(1)
        return {"status": "unreachable"}

    monkeypatch.setattr(house, "pull_media_lighting", fake_pull)

    async def scenario():
        async with spectra_app._standalone_lifespan(None):
            await asyncio.sleep(0.05)      # let the newly scheduled task run
            task = next((t for t in asyncio.all_tasks()
                         if t.get_name() == "spectra-media-lighting-pull"), None)
            assert task is not None, "no task named spectra-media-lighting-pull is running"
            assert not task.done(), "the lane ended instead of holding its retry wait"
            assert calls, "the lane never actually pulled while the app was up"
        names = {t.get_name() for t in asyncio.all_tasks()}
        assert "spectra-media-lighting-pull" not in names, "not cancelled on the way down"

    asyncio.run(scenario())


# ═══ 8. the deploy-time data half ══════════════════════════════════════════
#
# ONE field, ONE mode: Evening's `music_hue` "hold" -> "room". `music` is
# NOT this script's business — Standard, Evening and Dim already carry
# `music: "show"`, and River's accepted design is "flag on = exactly as
# today, except Evening's music_hue hold -> room". An earlier version that
# also pushed every named mode's `music` to "show" was caught at the
# 2026-11-30 deploy before it ran; section 8 now pins the narrow scope.

MODES_BEFORE = {
    "modes": [
        {"id": "a", "name": "Standard", "music": "show", "music_hue": "room",
         "notes": "his own"},
        {"id": "b", "name": "Evening", "music": "show", "music_hue": "hold"},
        {"id": "c", "name": "Dim", "music": "calm", "music_hue": "room"},
        {"id": "d", "name": "Night light", "music": "ignore", "music_hue": "hold"},
        {"id": "e", "name": "Away", "music": "ignore", "music_hue": "hold"},
        {"id": "f", "name": "TV", "music": "ignore", "music_hue": "hold"},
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


def _migrate(root: Path, *args) -> int:
    import scripts.migrate_media_lighting_modes as mig
    return mig.main(["--root", str(root), *args])


def _modes(root: Path) -> dict:
    data = json.loads((root / "storage" / "spectra" / "house_modes.json")
                      .read_text(encoding="utf-8"))
    return {m["name"]: m for m in data["modes"]}


def test_the_migration_defaults_to_evening_alone(modes_root):
    import scripts.migrate_media_lighting_modes as mig
    assert mig.DEFAULT_MODES == ("Evening",)
    assert mig.TARGET == {"music_hue": "room"}, "`music` is not this script's business"


def test_the_migration_is_a_dry_run_by_default(modes_root):
    assert _migrate(modes_root) == 0
    assert _modes(modes_root)["Evening"]["music_hue"] == "hold", "nothing written"


def test_the_migration_moves_evening_hue_and_leaves_every_other_mode(modes_root):
    assert _migrate(modes_root, "--apply") == 0
    after = _modes(modes_root)
    assert after["Evening"]["music_hue"] == "room", "his one asked-for change"
    assert after["Evening"]["music"] == "show", "`music` is never written"
    for before in MODES_BEFORE["modes"]:
        if before["name"] == "Evening":
            continue
        assert after[before["name"]] == before, (
            f"{before['name']} is not named on the command line — untouched")


def test_the_migration_never_touches_the_music_policy(modes_root):
    """The defect DJ caught: `music` "calm" -> "show" on a mode he tuned."""
    assert _migrate(modes_root, "--modes", "Standard,Evening,Dim", "--apply") == 0
    after = _modes(modes_root)
    assert after["Dim"]["music"] == "calm", "his own policy, never rewritten"
    assert after["Standard"] == MODES_BEFORE["modes"][0], "already right, untouched"
    assert after["Evening"]["music"] == "show"
    assert after["Evening"]["music_hue"] == "room"


def test_the_migration_reports_live_data_as_already_right(tmp_path):
    """What the fixed script says against the file DJ hand-fixed at deploy."""
    root = tmp_path / "live"
    (root / "storage" / "spectra").mkdir(parents=True)
    live = {"modes": [dict(m) for m in MODES_BEFORE["modes"]], "settings": {}}
    live['modes'][1]["music_hue"] = "room"
    (root / "storage" / "spectra" / "house_modes.json").write_text(
        json.dumps(live, indent=2), encoding="utf-8")
    before = (root / "storage" / "spectra" / "house_modes.json").read_text()
    assert _migrate(root, "--apply") == 0
    assert (root / "storage" / "spectra" / "house_modes.json").read_text() == before
    assert not (root / "storage" / "spectra" / "backups").exists(), "nothing to back up"


def test_the_migration_backs_the_file_up_before_it_writes(modes_root):
    _migrate(modes_root, "--apply")
    backups = sorted((modes_root / "storage" / "spectra" / "backups").iterdir())
    assert len(backups) == 1 and "pre-media-lighting" in backups[0].name
    assert json.loads(backups[0].read_text(encoding="utf-8")) == MODES_BEFORE


def test_the_migration_is_idempotent(modes_root):
    _migrate(modes_root, "--apply")
    first = (modes_root / "storage" / "spectra" / "house_modes.json").read_text()
    assert _migrate(modes_root, "--apply") == 0
    assert (modes_root / "storage" / "spectra" / "house_modes.json").read_text() == first
    backups = list((modes_root / "storage" / "spectra" / "backups").iterdir())
    assert len(backups) == 1, "the second run wrote nothing, so it backed nothing up"


def test_the_migration_refuses_a_mode_it_cannot_find(modes_root):
    assert _migrate(modes_root, "--modes", "Nope", "--apply") == 2
    assert _modes(modes_root)["Evening"]["music_hue"] == "hold"


def test_the_migration_changes_only_the_field_it_owns(modes_root):
    _migrate(modes_root, "--apply")
    after = _modes(modes_root)
    for before in MODES_BEFORE["modes"]:
        now = after[before["name"]]
        assert set(now) == set(before), f"{before['name']}: no field added or dropped"
        for key, value in before.items():
            if key == "music_hue" and before["name"] == "Evening":
                continue
            assert now[key] == value, f"{before['name']}.{key} moved"


def test_the_migration_never_moves_updated_ms(tmp_path):
    root = tmp_path / "r"
    (root / "storage" / "spectra").mkdir(parents=True)
    data = {"modes": [{"id": "b", "name": "Evening", "music": "show",
                       "music_hue": "hold", "updated_ms": 1234}], "settings": {}}
    (root / "storage" / "spectra" / "house_modes.json").write_text(json.dumps(data, indent=2))
    assert _migrate(root, "--modes", "Evening", "--apply") == 0
    after = _modes(root)["Evening"]
    assert after["music_hue"] == "room" and after["updated_ms"] == 1234, (
        "updated_ms moving would re-enter the mode on the engine's next tick")
