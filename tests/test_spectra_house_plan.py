"""The Live view's House plan, server side (spectra/services/house_plan.py).

Intent: Javi asked to see his house map in Spectra and add lights to it there
(the approved plan: a change is kept privately with backup and undo,
shows as waiting until the house map has it), and DJ's conditions for the two
files. The house below is invented; the real one never goes
into this public repository.
"""
from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from spectra import config as scfg
from spectra.api import house_plan as api
from spectra.services import house_plan

REPO = Path(__file__).resolve().parent.parent


def _light(spectra_id, position=None, sure="approximate", **more):
    return {"id": f"m-{spectra_id}", "spectra_id": spectra_id, "name": spectra_id, "level": "main",
            "room": "den", "placed": position is not None, "position": position, "run": None,
            "height_band": "high" if position else None, "sure": sure if position else None,
            "source": "owner", "date": "2026-01-01", "name_sure": "approximate",
            "name_note": None, **more}


def _export(version="v1", **lamp):
    return {"format": 1, "map_version": version, "units": "in", "origin": "a corner",
            "axes": "x east, y north",
            "rooms": [{"id": "den", "name": "Den", "level": "main", "sure": "approximate",
                       "kind": "room", "outline": [[0, 0], [120, 0], [120, 96], [0, 96]]}],
            "furniture": [],
            "lights": [_light("lamp", **{"position": [10.0, 20.0], **lamp}),
                       _light("shelf", [50.0, 60.0], sure="guess"), _light("new-lamp")]}


def _install(export) -> None:
    scfg.HOUSE_PLAN_MAP_FILE.write_text(json.dumps(export))


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(api.router, prefix="/spectra")
    return TestClient(app)


def _get(client):
    return client.get("/spectra/api/house-plan").json()


def _put(client, light_id, x, y, **more):
    return client.put("/spectra/api/house-plan/changes", json={"changes": {light_id: {
        "position": [x, y], "height_band": "high", **more}}})


def test_the_read_serves_the_export_as_written_and_writes_nothing(client):
    export = {**_export(), "openings": [], "a_field_this_code_does_not_know": 7}
    _install(export)
    written = scfg.HOUSE_PLAN_MAP_FILE.read_bytes()
    body = _get(client)
    assert body == {"map": export, "map_error": None, "changes": {}, "can_undo": False}
    assert scfg.HOUSE_PLAN_MAP_FILE.read_bytes() == written
    assert not scfg.HOUSE_PLAN_CHANGES_FILE.exists()


def test_with_no_export_yet_the_read_answers_an_empty_plan(client):
    assert _get(client)["map"] is None
    assert _get(client)["map_error"] is None


def test_a_change_waits_until_a_newer_export_holds_it_then_leaves(client, tmp_path):
    _install(_export())
    assert _put(client, "lamp", 30, 40).json()["changes"]["lamp"]["waiting"] is True
    newer = tmp_path / "newer.json"
    newer.write_text(json.dumps(_export("v2", position=[30.3, 40.0])))
    assert house_plan.install_map(newer) == "v2"
    assert scfg.HOUSE_PLAN_MAP_FILE.read_bytes() == newer.read_bytes()
    assert json.loads(Path(f"{scfg.HOUSE_PLAN_MAP_FILE}.bak").read_text())["map_version"] == "v1"
    body = _get(client)
    assert body["changes"] == {} and body["map"]["map_version"] == "v2"


def test_an_export_that_fails_the_check_is_not_installed(tmp_path):
    _install(_export())
    before = scfg.HOUSE_PLAN_MAP_FILE.read_bytes()
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({**_export(), "format": 2}))
    with pytest.raises(house_plan.HousePlanError):
        house_plan.install_map(bad)
    assert scfg.HOUSE_PLAN_MAP_FILE.read_bytes() == before


def test_an_accepted_suggestion_stays_waiting_and_undo_takes_it_back(client):
    _install(_export())
    accepted = _put(client, "shelf", 50, 60).json()
    # the map still calls it a guess, so the yes has not reached it
    assert accepted["changes"]["shelf"]["waiting"] is True and accepted["can_undo"]
    undone = client.post("/spectra/api/house-plan/undo").json()
    assert undone["changes"]["shelf"]["position"] == [50, 60]
    assert undone["can_undo"] is False


def test_undo_walks_back_press_by_press_to_where_the_light_was(client):
    _install(_export())
    _put(client, "lamp", 30, 40)
    _put(client, "lamp", 33, 40)
    first = client.post("/spectra/api/house-plan/undo").json()
    assert first["changes"]["lamp"]["position"] == [30, 40]
    second = client.post("/spectra/api/house-plan/undo").json()
    # back where the map has it, so nothing is left to carry to the map
    lamp = second["changes"]["lamp"]
    assert lamp["position"] == [10, 20] and lamp["waiting"] is False
    assert second["can_undo"] is False
    assert client.post("/spectra/api/house-plan/undo").status_code == 422
    assert Path(f"{scfg.HOUSE_PLAN_CHANGES_FILE}.bak").exists()


def test_placing_an_unplaced_light_and_undoing_it_takes_it_off_again(client):
    _install(_export())
    assert _put(client, "new-lamp", 5, 5).json()["changes"]["new-lamp"]["on_plan"] is True
    undone = client.post("/spectra/api/house-plan/undo").json()
    lamp = undone["changes"]["new-lamp"]
    assert lamp["on_plan"] is False and lamp["waiting"] is False


def _new_export(tmp_path, version, position) -> None:
    path = tmp_path / f"{version}.json"
    path.write_text(json.dumps(_export(version, position=position)))
    assert house_plan.install_map(path) == version


@pytest.mark.parametrize("put_back", [
    lambda client: _put(client, "lamp", 10, 20),
    lambda client: client.post("/spectra/api/house-plan/undo"),
], ids=["by a press", "by undo"])
def test_a_light_put_back_before_its_move_comes_back_in_an_export_is_not_lost(
        client, tmp_path, put_back):
    """Intent: the rule agreed for the program that carries changes to the
    house map, that only a new export ends a change. The map saves a move
    minutes before the export that holds it is installed; a light put back in
    between was dropped, and that export then showed the move for good."""
    _new_export(tmp_path, "v1", [10.0, 20.0])
    _put(client, "lamp", 30, 40)
    lamp = put_back(client).json()["changes"]["lamp"]
    assert lamp["position"] == [10, 20] and lamp["waiting"] is False

    _new_export(tmp_path, "v1", [10.0, 20.0])  # the same export, installed twice
    _new_export(tmp_path, "v2", [30.0, 40.0])  # the move the map had saved
    lamp = _get(client)["changes"]["lamp"]
    assert lamp["position"] == [10, 20] and lamp["waiting"] is True

    _new_export(tmp_path, "v3", [10.0, 20.0])  # the put-back, carried as well
    assert _get(client)["changes"] == {}


def test_an_unreadable_export_still_serves_the_changes_and_refuses_presses(client):
    _install(_export())
    _put(client, "lamp", 30, 40)
    scfg.HOUSE_PLAN_MAP_FILE.write_text("{ cut off")
    body = _get(client)
    assert body["map"] is None and "format 1" in body["map_error"]
    assert body["changes"]["lamp"]["position"] == [30, 40]
    assert house_plan.problem() == body["map_error"]
    assert _put(client, "lamp", 1, 1).status_code == 500


def test_unreadable_saved_changes_are_never_written_over(client):
    _install(_export())
    scfg.HOUSE_PLAN_CHANGES_FILE.write_text("not json")
    assert _put(client, "lamp", 30, 40).status_code == 500
    assert client.post("/spectra/api/house-plan/undo").status_code == 500
    assert scfg.HOUSE_PLAN_CHANGES_FILE.read_text() == "not json"
    assert "cannot be read" in house_plan.problem()


@pytest.mark.parametrize("sure", ["missing", None, "guessed"])
def test_an_export_that_loses_how_sure_a_spot_is_is_not_installed(tmp_path, sure):
    export = _export()
    if sure == "missing":
        del export["lights"][1]["sure"]
    else:
        export["lights"][1]["sure"] = sure
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps(export))
    with pytest.raises(house_plan.HousePlanError):
        house_plan.install_map(bad)
    assert not scfg.HOUSE_PLAN_MAP_FILE.exists()


@pytest.mark.parametrize("sure", ["measured", "confirmed", "unknown"])
def test_every_sureness_the_house_map_writes_is_accepted(tmp_path, sure):
    good = tmp_path / "good.json"
    good.write_text(json.dumps(_export(sure=sure)))
    assert house_plan.install_map(good) == "v1"


@pytest.mark.parametrize("break_it", [
    lambda store: store["changes"]["lamp"].pop("turn"),
    lambda store: store["changes"]["lamp"].update(position="north"),
    lambda store: store["undo"][0].update(lamp=None),
])
def test_a_malformed_saved_entry_is_a_stated_refusal(client, break_it):
    _install(_export())
    _put(client, "lamp", 30, 40)
    store = json.loads(scfg.HOUSE_PLAN_CHANGES_FILE.read_text())
    break_it(store)
    written = json.dumps(store)
    scfg.HOUSE_PLAN_CHANGES_FILE.write_text(written)
    answer = client.get("/spectra/api/house-plan")
    assert answer.status_code == 500 and "cannot be read" in answer.json()["detail"]
    assert "cannot be read" in house_plan.problem()
    assert client.post("/spectra/api/house-plan/undo").status_code == 500
    assert scfg.HOUSE_PLAN_CHANGES_FILE.read_text() == written


def test_the_status_page_gets_the_reason_presses_do_nothing():
    from spectra.app import create_app
    scfg.HOUSE_PLAN_CHANGES_FILE.write_text("not json")
    body = TestClient(create_app()).get("/api/status").json()
    assert "cannot be read" in body["house_plan_problem"]


def test_the_crew_reads_the_waiting_changes_through_its_service_with_access_off(tmp_path):
    from ops.spectra_service import config as conf, verbs
    from tests.spectra_service_fakes import FakeHA, FakeSystem, build_service
    from tests.test_spectra_service_verbs import ctx

    system = FakeSystem()
    service = build_service(tmp_path, system=system,
                            ha=FakeHA({conf.CREW_ACCESS: "off", conf.SLEEPING: "off"}))
    plan = {"map": None, "map_error": None, "can_undo": True,
            "changes": {"lamp": {"position": [30, 40], "waiting": True}}}
    system.answer("GET", service.config["spectra_url"] + "/api/house-plan", 200, plan)
    assert verbs.handle(service, ctx(), "house_plan_read", {}) == plan
    assert system.commands == []


#: not this repository's running code; hidden folders are left out as well
UNSEARCHED = {"tests", "web", "node_modules", "__pycache__", "scratch", "storage", "venv"}


def test_nothing_that_drives_a_light_imports_the_plan_store():
    """DJ's fence: a plan position is not a measurement. Only the view's own
    route, the status line and the install script may read the store."""
    allowed = {"spectra/api/house_plan.py", "spectra/app.py", "scripts/install_house_plan_map.py"}
    importers = set()
    for path in REPO.rglob("*.py"):
        relative = path.relative_to(REPO)
        if any(part in UNSEARCHED or part.startswith(".") for part in relative.parts):
            continue
        for node in ast.walk(ast.parse(path.read_bytes())):
            if isinstance(node, ast.ImportFrom):
                package = list(relative.parts[:-node.level]) if node.level else []
                module = ".".join(package + ([node.module] if node.module else []))
                names = [f"{module}.{a.name}" for a in node.names]
            elif isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            else:
                continue
            if any(n == "spectra.services.house_plan" or n.startswith("spectra.services.house_plan.")
                   for n in names):
                importers.add(relative.as_posix())
    assert importers == allowed
