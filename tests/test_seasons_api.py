"""HOUSE SEASONS' wire (spectra/api/house.py's season routes).

  1. The six routes mount and answer.
  2. Selecting is idempotent and always 200 with a status word; an unknown
     NAME is 404 — a typo in a request, not a heartbeat.
  3. validate_season REFUSES what must never run and WARNS about what he may
     be part-way through authoring, the same split validate_mode uses.
  4. A name clash is 409, never an overwrite.
  5. HOME ASSISTANT's own payload works, including turning a no-dates season
     on and off (the Admiral, 2026-12-01, on Winter: "use home assistant").
"""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest


@pytest.fixture
def client(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from spectra import config as scfg
    from spectra.app import create_app
    from spectra.models.scene import SceneV2
    monkeypatch.setattr(scfg, "ROOM_CONTROLS_FILE", tmp_path / "room_controls.json")
    monkeypatch.setattr(scfg, "HOUSE_MODES_FILE", tmp_path / "house_modes.json")
    monkeypatch.setattr(scfg, "HOUSE_STATE_FILE", tmp_path / "house_state.json")
    monkeypatch.setattr(scfg, "SEASONS_FILE", tmp_path / "seasons.json")
    monkeypatch.setattr(scfg, "SCENES_FILE", tmp_path / "scenes.json")
    monkeypatch.setattr(scfg, "COLOR_SETS_FILE", tmp_path / "color_sets.json")
    (tmp_path / "color_sets.json").write_text(json.dumps({
        "calm": {"id": "calm", "name": "Calm", "kind": "group",
                 "members": [{"color_set_id": "xmas"}]},
        "xmas": {"id": "xmas", "name": "Christmas Classic", "kind": "set",
                 "entries": []}}))
    fx_dir = tmp_path / "fx-live"
    fx_dir.mkdir()
    (fx_dir / "config.json").write_text(json.dumps(
        {"devices": [{"id": "crystal", "type": "wled",
                      "config": {"name": "Crystal"}}], "virtuals": []}))
    monkeypatch.setattr(scfg, "FX_LIVE_CONFIG_DIR", fx_dir)
    from fx import light_ownership
    monkeypatch.setattr(light_ownership, "load",
                        lambda: SimpleNamespace(owner=light_ownership.RELEASED))
    from spectra.services import house, house_store, scene_store
    house_store.reset_memory()
    house.reset()
    scene = SceneV2(name="House Fish")
    scene_store.save(scene)
    c = TestClient(create_app())
    c.post("/api/house/modes", json={
        "name": "Standard", "ha_aliases": ["Daytime"],
        "scenes": [{"scene_id": scene.id}], "color_sets": [{"card_id": "calm"}]})
    # His real Night light's shape: it ignores music and nothing about it
    # ever moves on its own — the mode THE SLEEP CLAUSE is a fence around.
    c.post("/api/house/modes", json={
        "name": "Night light", "music": "ignore",
        "flow": {"scene_every_min": 0.0, "journey_deg_per_min": 0.0,
                 "intensity": 0.25},
        "scenes": [{"scene_id": scene.id}], "color_sets": [{"card_id": "calm"}]})
    c.scene_id = scene.id
    return c


XMAS_WINDOW = {"start": {"kind": "nth_weekday", "month": 11, "weekday": 3,
                         "n": 4, "offset_days": 1},
               "end": {"kind": "fixed", "month": 1, "day": 6}}


def _create(c, **kw):
    body = {"name": "Christmas", "auto": True, "windows": [XMAS_WINDOW],
            "modes": {"Standard": {"color_sets": [{"card_id": "xmas"}]}}}
    body.update(kw)
    return c.post("/api/house/seasons", json=body)


# ═══ 1. the routes ═════════════════════════════════════════════════════════

def test_the_season_routes_mount_and_answer(client):
    r = client.get("/api/house/seasons")
    assert r.status_code == 200
    body = r.json()
    assert body["seasons"] == [] and body["summary"] == []
    assert body["auto_enabled"] is True, "the date clock ships on"
    assert body["active_season_id"] is None

    r = client.get("/api/house/season")
    assert r.status_code == 200
    assert r.json()["season"]["season"] is None


def test_a_season_is_created_read_back_and_deleted(client):
    r = _create(client)
    assert r.status_code == 200, r.json()
    sid = r.json()["season"]["id"]

    rows = client.get("/api/house/seasons").json()
    assert [s["name"] for s in rows["seasons"]] == ["Christmas"]
    assert rows["summary"][0]["windows"] == ["27 Nov → 6 Jan"] or \
        rows["summary"][0]["windows"][0].endswith("6 Jan")
    assert rows["summary"][0]["modes"] == ["Standard"]

    assert client.delete(f"/api/house/seasons/{sid}").status_code == 200
    assert client.get("/api/house/seasons").json()["seasons"] == []
    assert client.delete(f"/api/house/seasons/{sid}").status_code == 404


def test_deleting_the_season_that_is_on_clears_it(client):
    sid = _create(client).json()["season"]["id"]
    client.post("/api/house/season", json={"season": "Christmas"})
    assert client.get("/api/house/season").json()["season"]["season"]["name"] \
        == "Christmas"
    out = client.delete(f"/api/house/seasons/{sid}").json()
    assert out["cleared"] is True
    assert client.get("/api/house/season").json()["season"]["season"] is None


# ═══ 2. selecting ══════════════════════════════════════════════════════════

def test_selecting_is_idempotent_and_always_200(client):
    _create(client)
    r = client.post("/api/house/season", json={"season": "Christmas"})
    assert r.status_code == 200 and r.json()["status"] == "applied"
    for _ in range(3):
        r = client.post("/api/house/season", json={"season": "Christmas"})
        assert r.status_code == 200 and r.json()["status"] == "unchanged"
    r = client.put("/api/house/season", json={"clear": True})
    assert r.status_code == 200 and r.json()["season"] is None


def test_an_unknown_season_name_is_404(client):
    _create(client)
    r = client.post("/api/house/season", json={"season": "Chrismas"})
    assert r.status_code == 404
    assert "Chrismas" in r.json()["detail"]
    assert r.json()["known_seasons"] == ["Christmas"]


def test_an_empty_or_source_only_payload_never_clears_a_season(client):
    """`{}` and a payload naming neither `season` nor `clear` (such as
    River's automation with a templated season name that rendered empty)
    must never be read as a clear — only an explicit `clear: true` or an
    off-word `season` takes the house out of its season."""
    _create(client)
    client.post("/api/house/season", json={"season": "Christmas"})
    assert client.get("/api/house/season").json()["season"]["season"]["name"] \
        == "Christmas"

    r = client.post("/api/house/season", json={})
    assert r.status_code == 422
    assert client.get("/api/house/season").json()["season"]["season"]["name"] \
        == "Christmas"

    r = client.post("/api/house/season", json={"source": "ha"})
    assert r.status_code == 422
    assert client.get("/api/house/season").json()["season"]["season"]["name"] \
        == "Christmas"

    r = client.post("/api/house/season", json={"clear": True})
    assert r.status_code == 200
    assert client.get("/api/house/season").json()["season"]["season"] is None

    client.post("/api/house/season", json={"season": "Christmas"})
    r = client.post("/api/house/season", json={"season": "off"})
    assert r.status_code == 200
    assert client.get("/api/house/season").json()["season"]["season"] is None


def test_the_date_clock_switch_is_the_same_route(client):
    r = client.post("/api/house/season", json={"auto": False})
    assert r.status_code == 200 and r.json()["auto_enabled"] is False
    assert client.get("/api/house/seasons").json()["auto_enabled"] is False
    r = client.post("/api/house/season", json={"auto": True})
    assert r.json()["auto_enabled"] is True


def test_the_switch_and_a_season_can_be_sent_together(client):
    _create(client)
    r = client.post("/api/house/season",
                    json={"auto": False, "season": "Christmas"})
    assert r.status_code == 200
    assert r.json()["status"] == "applied" and r.json()["auto_enabled"] is False


# ═══ 3. validate_season ════════════════════════════════════════════════════

def test_a_scene_or_colour_set_that_does_not_exist_refuses_the_save(client):
    r = _create(client, modes={"Standard": {"scenes": [{"scene_id": "nope"}]}})
    assert r.status_code == 422 and "no scene" in r.json()["detail"]
    r = _create(client, modes={"Standard": {"color_sets": [{"card_id": "nope"}]}})
    assert r.status_code == 422 and "no colour set" in r.json()["detail"]


def test_a_season_may_not_set_music_on_a_mode(client):
    """The hard rule: a season must never be able to disarm the music show.

    The realistic shape is a forbidden field inside a REAL mode's own
    overlay (mode NAME "Standard") — not a mode literally named "music",
    which Season's own `extra="ignore"` would quietly drop with no error
    at all, never happens for a real house mode, and so is no longer what
    this guard checks."""
    r = _create(client, modes={"Standard": {"music": "show"}})
    assert r.status_code == 422
    assert "may not set 'music'" in r.json()["detail"]
    r = _create(client, modes={"Standard": {"ha_aliases": ["Evening"]}})
    assert r.status_code == 422 and "ha_aliases" in r.json()["detail"]
    r = _create(client, modes={"Standard": {"transitions": {"button_glide_s": 1}}})
    assert r.status_code == 422
    assert "may not set 'transitions'" in r.json()["detail"]


def test_a_non_dict_modes_field_is_refused_422_never_500(client):
    """The forbidden-key guard runs on the raw body before Season(**raw)
    validates it, so a client sending a truthy non-dict `modes` must still
    land on pydantic's own clean 422 rather than crash the guard itself."""
    for bad in (["not", "a", "dict"], "a string", True):
        r = _create(client, modes=bad)
        assert r.status_code == 422, (bad, r.status_code, r.text)
        assert "modes" in r.json()["detail"]


def test_a_season_may_not_set_a_quiet_mode_moving(client):
    """THE SLEEP CLAUSE at authoring time: Night light ignores music and
    never changes on its own, so a season may change how it LOOKS but may
    not give it a clock."""
    r = _create(client, modes={"Night light": {
        "flow": {"reroll_every_min": 3.0}}})
    assert r.status_code == 422
    assert "never changes on its own" in r.json()["detail"]
    # and the switch ON ITS OWN counts: reroll_every_min defaults to 3.0 on
    # HouseFlow and his stored modes carry no such key, so flipping only
    # colour_change would start a static mode moving every three minutes.
    r = _create(client, modes={"Night light": {
        "flow": {"colour_change": "reroll"}}})
    assert r.status_code == 422
    assert "never changes on its own" in r.json()["detail"]
    r = _create(client, modes={"Night light": {
        "flow": {"journey_deg_per_min": 10.0}}})
    assert r.status_code == 422
    r = _create(client, modes={"Night light": {
        "flow": {"scene_every_min": 5.0}}})
    assert r.status_code == 422

    # changing how it LOOKS is fine, and so is a flow field that moves nothing
    r = _create(client, modes={"Night light": {
        "color_sets": [{"card_id": "xmas"}]}})
    assert r.status_code == 200, r.json()
    r = _create(client, name="Dimmer", modes={"Night light": {
        "flow": {"intensity": 0.1, "reroll_fade_s": 8.0}}})
    assert r.status_code == 200, r.json()

    # an ORDINARY mode may be set moving by a season — the refusal is about
    # the ones he deliberately made still, not about flow overlays at large
    r = _create(client, name="Busy", modes={"Standard": {
        "flow": {"colour_change": "reroll", "reroll_every_min": 10.0}}})
    assert r.status_code == 200, r.json()


def test_an_unworkable_window_refuses_the_save(client):
    r = _create(client, windows=[{"start": {"kind": "fixed", "month": 2, "day": 30},
                                  "end": {"kind": "fixed", "month": 3, "day": 2}}])
    assert r.status_code == 422


def test_warnings_do_not_refuse_the_save(client):
    r = _create(client, modes={})
    assert r.status_code == 200
    assert any("does not overlay any mode" in w for w in r.json()["warnings"])

    r = _create(client, name="Blank", auto=True, windows=[],
                modes={"Standard": {"color_sets": [{"card_id": "xmas"}]}})
    assert r.status_code == 200
    assert any("has no dates" in w for w in r.json()["warnings"])

    r = _create(client, name="Typo", modes={
        "Standarrd": {"color_sets": [{"card_id": "xmas"}]}})
    assert r.status_code == 200
    assert any("no house mode is called" in w for w in r.json()["warnings"])


def test_sets_nothing_warning_respects_the_mix(client):
    """An explicitly emptied pool is a real suppression under `mix:
    "replace"` (sets something) but a no-op under `mix: "add"` (appends
    nothing, same as leaving it unset) — the warning must track that."""
    r = _create(client, name="Christmas Add",
                modes={"Standard": {"scenes": [], "mix": "add"}})
    assert r.status_code == 200
    assert any("sets nothing" in w for w in r.json()["warnings"])

    r = _create(client, name="Christmas Replace",
                modes={"Standard": {"scenes": [], "mix": "replace"}})
    assert r.status_code == 200
    assert not any("sets nothing" in w for w in r.json()["warnings"])


def test_a_malformed_season_is_422_with_the_field_named(client):
    r = client.post("/api/house/seasons", json={"name": "   "})
    assert r.status_code == 422 and "name" in r.json()["detail"]
    r = client.post("/api/house/seasons", json={
        "name": "Bad", "windows": [{"start": {"kind": "fixed", "month": 10}}]})
    assert r.status_code == 422


# ═══ 4. a name clash ═══════════════════════════════════════════════════════

def test_a_name_clash_is_409_and_never_an_overwrite(client):
    first = _create(client).json()["season"]["id"]
    r = client.post("/api/house/seasons",
                    json={"name": "christmas", "modes": {}})
    assert r.status_code == 409 and "already exists" in r.json()["detail"]
    rows = client.get("/api/house/seasons").json()["seasons"]
    assert len(rows) == 1 and rows[0]["id"] == first
    assert rows[0]["modes"], "the original overlay survived the clash"


def test_saving_the_same_id_updates_it_in_place(client):
    season = _create(client).json()["season"]
    season["notes"] = "the tree is up"
    r = client.post("/api/house/seasons", json=season)
    assert r.status_code == 200
    rows = client.get("/api/house/seasons").json()["seasons"]
    assert len(rows) == 1 and rows[0]["notes"] == "the tree is up"
    assert rows[0]["created_ms"] == season["created_ms"]


# ═══ 5. Home Assistant's own call ══════════════════════════════════════════

def test_home_assistants_payload_turns_a_no_dates_season_on_and_off(client):
    """The exact rest_command bodies documented in spectra/api/house.py's
    "FOR HOME ASSISTANT" block, for the season River's weather automation
    drives (the Admiral, 2026-12-01, on Winter: "use home assistant")."""
    r = _create(client, name="Winter", auto=False, windows=[],
                modes={"Standard": {"color_sets": [{"card_id": "xmas"}]}})
    assert r.status_code == 200

    r = client.post("/api/house/season",
                    json={"season": "Winter", "source": "ha"})
    assert r.status_code == 200 and r.json()["status"] == "applied"
    st = client.get("/api/house/season").json()["season"]
    assert st["season"]["name"] == "Winter" and st["source"] == "ha"
    assert st["window"] == "no dates — turned on by hand or by Home Assistant"
    assert st["clock_season"] is None, "the clock never selects a no-dates season"

    r = client.post("/api/house/season",
                    json={"clear": True, "source": "ha"})
    assert r.status_code == 200 and r.json()["season"] is None


def test_the_engine_status_carries_the_season_for_home_assistant(client):
    _create(client)
    client.post("/api/house/season", json={"season": "Christmas"})
    lighting = client.get("/api/house/mode").json()
    assert lighting["season"]["season"]["name"] == "Christmas"
    assert lighting["season"]["overlaid_modes"] == ["Standard"]
