"""THE LIGHT SHOW, phase 1 — the action catalogue, sets, End show, the gate,
and room effects as a first-class action (spectra/services/show_actions.py,
show_output.py, show_store.py). The per-fixture output layer itself is
proven at the transport in tests/test_device_output_landing.py; this file
proves what the show DOES with it and with every other action, against the
real stores in a scratch directory. No live access, ever: ownership, the
live host and SpotFX's colour-set API are faked at their seams.
"""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from fx import device_output
from spectra.models.light_show import ActionSet, ShowAction
from spectra.services import (room_controls, scene_store, show_actions,
                              show_output, show_store)


class Registry:
    """The SHAPE of fx's real `Virtuals`/`Devices` registries: iterable ids,
    `.get()`, `.values()` — and deliberately NO `.items()`/`[]`. A plain dict
    here is how a supervisor crash on the live host once passed every test."""

    def __init__(self, objs):
        self._o = dict(objs)

    def __iter__(self):
        return iter(self._o)

    def get(self, *a):
        return self._o.get(*a)

    def values(self):
        return self._o.values()


@pytest.fixture
def room(tmp_path, monkeypatch, facade_writes_nowhere):
    """A scratch room: stores repointed, reconcilers inert, SPECTRA "owns",
    and a fake live host with three fixtures behind one shared virtual.

    SPECTRA owning it is now stated twice over: `_isolated_owned_room`
    (tests/conftest.py, autouse) seeds the record, and
    `facade_writes_nowhere` installs the facade half `fx_seam` also requires
    — the fake live host alone never satisfied it, and before SPECTRA was
    the only world these writes quietly took the retired HTTP transport
    instead."""
    from spectra import config as scfg
    monkeypatch.setattr(scfg, "SCENES_FILE", tmp_path / "scenes.json")
    monkeypatch.setattr(scfg, "ROOM_CONTROLS_FILE", tmp_path / "room_controls.json")
    monkeypatch.setattr(scfg, "ROOM_EFFECTS_FILE", tmp_path / "room_effects.json")
    calls = []

    async def none(*a, **kw):
        calls.append(kw)
        return None
    for name in ("reconcile_ambient_if_changed", "reconcile_dark_light_if_changed",
                 "reconcile_force_scene_if_changed", "reconcile_force_color_if_changed"):
        monkeypatch.setattr(room_controls, name, none)
    gate = {"reason": None}
    monkeypatch.setattr(show_output, "refusal", lambda: gate["reason"])

    dev = lambda did, name: SimpleNamespace(id=did, name=name, type="dummy", frozen=False)
    host = SimpleNamespace(
        devices=Registry({"tv": dev("tv", "TV backlight"), "sl": dev("sl", "Sconce left"),
                          "cr": dev("cr", "Crystal")}),
        virtuals=Registry({"tv-mapper": SimpleNamespace(active=True, _segments=[
            ["tv", 0, 9, False], ["sl", 0, 9, False]]),
            "crystal-mapper": SimpleNamespace(active=True, _segments=[["cr", 0, 9, False]])}))
    from spectra.services import live_host
    monkeypatch.setattr(live_host.live, "host", host)
    from fx import device_model
    monkeypatch.setattr(device_model, "get_virtuals_for_category",
                        lambda c: {"Strips": ["tv-mapper"], "Matrix": ["crystal-mapper"]}.get(c, []))
    written = {}

    async def color_writer(cid, disabled):
        before = written.get(cid, False)
        written[cid] = disabled
        return before
    monkeypatch.setattr(show_actions, "color_set_writer", color_writer)
    return SimpleNamespace(gate=gate, host=host, calls=calls, color=written)


def A(kind, **params):
    return ShowAction(kind=kind, params=params)


def fire(actions, **kw):
    return asyncio.run(show_actions.fire(actions, name="t", **kw))


# ── the catalogue ──────────────────────────────────────────────────────────

def test_catalogue_carries_his_list_and_the_addons():
    kinds = {k["kind"] for k in show_actions.catalogue()["kinds"]}
    assert {"ambient", "display_mode", "force_scene", "force_color",
            "scene_enabled", "color_set_enabled", "device_state", "level",
            "flash", "drift_gradient", "scene_change_mode", "fire_scene",
            "apply_color_set", "room_effect", "stop_room_effect",
            "pause"} <= kinds


def test_registry_is_the_extension_point():
    async def apply(p, ctx):
        return show_actions.Outcome("applied", f"poked {p['n']:g}")
    show_actions.register(show_actions.ActionKind(
        name="poke", label="Poke", group="control",
        params=[show_actions.Param("n", "number", min=0, max=5, default=1)],
        help="", restore="", apply=apply, needs_room=False))
    try:
        run = fire([A("poke", n=3)])
        assert run["steps"][0]["status"] == "applied"
        assert run["steps"][0]["detail"] == "poked 3"
        assert "poke" in {k["kind"] for k in show_actions.catalogue()["kinds"]}
    finally:
        show_actions.ACTION_KINDS.pop("poke")


def test_validation_names_the_problem():
    with pytest.raises(show_actions.ActionError, match="unknown parameter"):
        show_actions.validate("display_mode", {"mode": "dark", "nonsense": 1})
    with pytest.raises(show_actions.ActionError, match="not one of"):
        show_actions.validate("display_mode", {"mode": "purple"})
    with pytest.raises(show_actions.ActionError, match="above the maximum"):
        show_actions.validate("level", {"target": {"kind": "everything"}, "level": 900})
    with pytest.raises(show_actions.ActionError, match="needs a duration"):
        show_actions.validate("level", {"target": {"kind": "everything"},
                                        "until": "time", "duration_s": 0})


# ── room settings: one write, a baseline, End show ────────────────────────

def test_consecutive_room_settings_coalesce_into_one_save(room, monkeypatch):
    saves = []
    real = room_controls.apply_patch

    async def spy(body, **kw):
        saves.append(dict(body))
        return await real(body, **kw)
    monkeypatch.setattr(room_controls, "apply_patch", spy)
    run = fire([A("display_mode", mode="dark"), A("scene_change_mode", mode="analysed"),
                A("ambient", on=True, speed="snap")])
    assert run["state"] == "done"
    assert saves == [{"display_mode": "dark", "scene_change_mode": "analysed",
                      "ambient_enabled": True}]
    st = room_controls.load_room_controls()
    assert st.display_mode == "dark" and st.ambient_enabled is True


def test_end_show_restores_settings_but_leaves_his_own_changes(room):
    fire([A("display_mode", mode="light"), A("scene_change_mode", mode="transitions")])
    # he changes one of them by hand afterwards
    asyncio.run(room_controls.apply_patch({"scene_change_mode": "analysed"}))
    report = asyncio.run(show_actions.end_show())
    st = room_controls.load_room_controls()
    assert st.display_mode == "default"                 # put back
    assert st.scene_change_mode == "analysed"           # his, left alone
    assert [x["key"] for x in report["left_alone"]] == ["room:scene_change_mode"]
    assert show_store.state().baselines == {}


def test_changing_a_setting_twice_keeps_the_first_original(room):
    fire([A("display_mode", mode="dark")])
    fire([A("display_mode", mode="light")])
    asyncio.run(show_actions.end_show())
    assert room_controls.load_room_controls().display_mode == "default"


def test_scene_toggle_is_a_single_key_raw_patch(room, tmp_path):
    from spectra import config as scfg
    from spectra.models.scene import SceneV2
    s = SceneV2(name="Fish")
    raw = {s.id: {**json.loads(s.model_dump_json()), "legacy_marker": "keep me"}}
    scfg.SCENES_FILE.write_text(json.dumps(raw))
    run = fire([A("scene_enabled", scenes=[s.id], enabled=False)])
    assert run["steps"][0]["status"] == "applied"
    after = json.loads(scfg.SCENES_FILE.read_text())[s.id]
    assert after["disabled"] is True and after["legacy_marker"] == "keep me"
    asyncio.run(show_actions.end_show())
    assert json.loads(scfg.SCENES_FILE.read_text())[s.id]["disabled"] is False


def test_color_set_toggle_goes_through_the_writer_and_is_restored(room, monkeypatch):
    from spectra.services import color_sets
    monkeypatch.setattr(color_sets, "get_by_id",
                        lambda cid: SimpleNamespace(name="Blues", disabled=room.color.get(cid, False)))
    fire([A("color_set_enabled", color_sets=["blues"], enabled=False)])
    assert room.color["blues"] is True
    asyncio.run(show_actions.end_show())
    assert room.color["blues"] is False


# ── the gate ───────────────────────────────────────────────────────────────

def test_every_step_is_refused_with_a_reason_when_the_show_may_not_act(room):
    room.gate["reason"] = "the room is released"
    run = fire([A("display_mode", mode="dark"),
                A("device_state", target={"kind": "everything"}, state="dark")])
    assert run["state"] == "refused"
    assert all(s["status"] == "refused" and "released" in s["detail"] for s in run["steps"])
    assert room_controls.load_room_controls().display_mode == "default"
    assert device_output.snapshot() == {}


def test_standdown_reason_names_a_preview(monkeypatch):
    from spectra.services import preview_pause
    monkeypatch.setattr(preview_pause, "active", lambda: True)
    assert "preview" in show_output.standdown_reason()


def test_redarken_scope_narrows_only_when_it_is_the_sole_reason(monkeypatch):
    """HOUS-319-1 (option 3): a held room's redarken may narrow the output
    suspension to its own in-scope devices, but only while it is the ONE
    thing standing the show down — a preview that starts concurrently (not
    gated on the redarken by anything upstream) must still get the
    original whole-room suspension, because nothing here says which
    devices the preview is reaching."""
    from spectra.services import night_held_dark, preview_pause
    monkeypatch.setattr(night_held_dark, "is_redarken_window_active",
                        lambda: True)
    monkeypatch.setattr(night_held_dark, "suspended_device_scope",
                        lambda: frozenset({"north-dev"}))
    monkeypatch.setattr(preview_pause, "active", lambda: False)
    assert show_output._redarken_suspend_scope() == frozenset({"north-dev"})

    monkeypatch.setattr(preview_pause, "active", lambda: True)
    assert show_output._redarken_suspend_scope() is None


def test_the_api_refuses_a_fire_with_409(room, monkeypatch):
    from fastapi.testclient import TestClient
    from spectra.app import create_app
    room.gate["reason"] = "a camera run is measuring the room"
    client = TestClient(create_app())
    r = client.post("/api/light-show/fire",
                    json={"actions": [{"kind": "display_mode", "params": {"mode": "dark"}}]})
    assert r.status_code == 409 and "camera run" in r.json()["detail"]


# ── device actions ─────────────────────────────────────────────────────────

def test_category_resolves_to_its_fixtures_and_one_fixture_alone(room):
    assert show_output.resolve_target({"kind": "category", "id": "Strips"})[0] == ["tv", "sl"]
    assert show_output.resolve_target({"kind": "fixture", "id": "sl"})[0] == ["sl"]
    devices, problems = show_output.resolve_target({"kind": "fixture", "id": "nope"})
    assert devices == [] and "nope" in problems[0]


def test_device_state_steady_defaults_to_the_ambient_colour(room):
    run = fire([A("device_state", target={"kind": "fixture", "id": "sl"}, state="steady")])
    assert run["steps"][0]["status"] == "applied"
    tg = device_output.target("sl")
    assert tg.state == "steady" and tg.color is not None
    assert "sl" in show_store.state().holds


def test_end_show_lets_every_fixture_go(room):
    fire([A("device_state", target={"kind": "category", "id": "Strips"}, state="dark"),
          A("level", target={"kind": "fixture", "id": "cr"}, level=30, until="released")])
    assert set(show_store.state().holds) == {"tv", "sl"}
    report = asyncio.run(show_actions.end_show(fade_ms=0))
    assert set(report["released_devices"]) == {"tv", "sl", "cr"}
    assert show_store.state().holds == {} and show_store.state().levels == []
    device_output.prune()
    assert device_output.snapshot() == {}


def test_levels_on_different_targets_stack_and_end_on_their_own(room, monkeypatch):
    t = {"now": 1_000_000}
    monkeypatch.setattr(show_output, "now_ms", lambda: t["now"])
    fire([A("level", target={"kind": "fixture", "id": "cr"}, level=50,
            fade_in_ms=0, duration_s=10),
          A("level", target={"kind": "everything"}, level=50,
            fade_in_ms=0, until="scene_change")])
    assert device_output.target("cr").level == pytest.approx(0.25)
    show_output.on_scene_change()
    assert device_output.target("cr").level == pytest.approx(0.5)
    t["now"] += 11_000
    show_output._was_live = True
    show_output.tick()
    assert show_store.state().levels == []


def test_a_level_on_the_same_target_restarts_instead_of_stacking(room, monkeypatch):
    """His report, 2026-10-08: firing the same step twice left two holds
    listed (compounding) instead of restarting the one. Re-firing a level
    on the SAME exact target now RESTARTS it — the newest value/until
    wins and there is never more than one."""
    fire([A("level", target={"kind": "fixture", "id": "cr"}, level=50,
            fade_in_ms=0, duration_s=10)])
    assert device_output.target("cr").level == pytest.approx(0.5)
    assert len(show_store.state().levels) == 1

    fire([A("level", target={"kind": "fixture", "id": "cr"}, level=50,
            fade_in_ms=0, until="scene_change")])
    # restarted, never stacked: still 0.5 (not 0.25), and still one hold
    assert device_output.target("cr").level == pytest.approx(0.5)
    assert len(show_store.state().levels) == 1
    assert show_store.state().levels[0].until == "scene_change"

    show_output.on_scene_change()
    assert show_store.state().levels == []


def test_a_release_drops_every_hold_before_the_fade(room):
    fire([A("device_state", target={"kind": "everything"}, state="dark")])
    show_output.on_release()
    assert device_output.snapshot() == {}
    assert show_store.state().holds == {}


def test_holds_survive_a_restart_and_an_expired_level_does_not(room, monkeypatch):
    t = {"now": 5_000_000}
    monkeypatch.setattr(show_output, "now_ms", lambda: t["now"])
    fire([A("device_state", target={"kind": "fixture", "id": "tv"}, state="dark"),
          A("level", target={"kind": "fixture", "id": "cr"}, level=40, duration_s=5)])
    show_store.reset_memory()
    device_output.clear_all()
    t["now"] += 6_000
    result = show_output.repush()
    assert result["holds"] == ["tv"] and result["levels"] == 0
    assert device_output.target("tv").state == "dark"


# ── sets ───────────────────────────────────────────────────────────────────

def test_a_set_with_a_pause_returns_at_the_pause_and_finishes_later(room):
    async def go():
        s = show_store.put_set(ActionSet(name="Intermission", actions=[
            A("display_mode", mode="dark"), A("pause", seconds=0.2),
            A("device_state", target={"kind": "fixture", "id": "cr"}, state="dark")]))
        first = await show_actions.fire_set("intermission")
        assert first["steps"][0]["status"] == "applied"
        assert first["steps"][2]["status"] == "pending"
        await asyncio.sleep(0.4)
        return show_actions.runs()[0], s
    final, s = asyncio.run(go())
    assert final["state"] == "done" and final["set_id"] == s.id
    assert [x["status"] for x in final["steps"]] == ["applied"] * 3


def test_partial_failure_names_the_step_that_did_not_run(room):
    run = fire([A("display_mode", mode="dark"),
                A("device_state", target={"kind": "fixture", "id": "ghost"}, state="dark"),
                A("flash", target={"kind": "fixture", "id": "cr"})])
    assert run["state"] == "partial"
    statuses = [s["status"] for s in run["steps"]]
    assert statuses == ["applied", "failed", "applied"]
    assert "ghost" in run["steps"][1]["detail"]


def test_set_names_are_unique_ignoring_case(room):
    show_store.put_set(ActionSet(name="Blackout"))
    with pytest.raises(show_store.SetNameTaken):
        show_store.put_set(ActionSet(name="blackout"))


def test_after_id_places_a_new_set_right_after_the_named_one(room):
    """Duplicate (the Admiral, 2026-10-08): the copy lands right after the
    original in his list, not appended at the end. An update of an
    EXISTING set ignores after_id and keeps its own position; an
    unresolvable after_id falls back to appending, like plain "+ New"."""
    a = show_store.put_set(ActionSet(name="A"))
    b = show_store.put_set(ActionSet(name="B"))
    c = show_store.put_set(ActionSet(name="C"), after_id=a.id)
    assert [s.name for s in show_store.list_sets()] == ["A", "C", "B"]

    # updating an existing set never moves it, even with after_id set
    show_store.put_set(b.model_copy(update={"notes": "x"}), after_id=c.id)
    assert [s.name for s in show_store.list_sets()] == ["A", "C", "B"]

    d = show_store.put_set(ActionSet(name="D"), after_id="no-such-id")
    assert [s.name for s in show_store.list_sets()] == ["A", "C", "B", "D"]
    assert d.name == "D"


def test_duplicate_set_via_the_api_is_independent_saves_fires_and_is_placed_right_after(room):
    """End to end over the real route (spectra/api/light_show.py): the
    front end's "⧉ Duplicate" POSTs the whole set back with a fresh id
    and `after_id`. Proves the wire contract, not just put_set()."""
    from fastapi.testclient import TestClient
    from spectra.app import create_app
    client = TestClient(create_app())

    original = client.post("/api/light-show/sets", json={
        "name": "Dinner Party",
        "actions": [{"kind": "device_state",
                     "params": {"target": {"kind": "fixture", "id": "cr"}, "state": "dark"}}],
    }).json()
    other = client.post("/api/light-show/sets", json={"name": "Quiet", "actions": []}).json()

    copy = client.post("/api/light-show/sets", json={
        "name": "Dinner Party copy", "notes": "",
        "actions": original["actions"],
        "after_id": original["id"],
    }).json()
    assert copy["id"] != original["id"]
    assert [s["name"] for s in client.get("/api/light-show/sets").json()["sets"]] == \
        ["Dinner Party", "Dinner Party copy", "Quiet"]

    # the copy fires on its own
    run = client.post(f"/api/light-show/sets/{copy['id']}/fire").json()
    assert run["steps"][0]["status"] == "applied"

    # editing the copy never touches the original
    client.post("/api/light-show/sets", json={
        "id": copy["id"], "name": copy["name"],
        "actions": [{"kind": "device_state",
                     "params": {"target": {"kind": "fixture", "id": "cr"}, "state": "show"}}],
    })
    sets = {s["name"]: s for s in client.get("/api/light-show/sets").json()["sets"]}
    assert sets["Dinner Party"]["actions"][0]["params"]["state"] == "dark"
    assert sets["Dinner Party copy"]["actions"][0]["params"]["state"] == "show"
    assert sets["Quiet"]["id"] == other["id"]


def test_conflicts_inside_a_set_are_named_and_later_wins(room):
    acts = [A("display_mode", mode="dark"), A("display_mode", mode="light")]
    assert "step 2 wins" in show_actions.conflicts(acts)[0]
    fire(acts)
    assert room_controls.load_room_controls().display_mode == "light"


def test_preview_writes_nothing(room):
    out = show_actions.preview([A("display_mode", mode="dark")])
    assert "→ 'dark'" in out[0]["change"]
    assert room_controls.load_room_controls().display_mode == "default"


# ── room effects as a first-class action ───────────────────────────────────

class StubRunner(show_actions.RoomEffectRunner):
    """A stub room effect: records what the show asked of room_effects' one
    entry point. A NEW room effect kind ('stub_pulse') — the show needs no
    change to arm or trigger it."""

    def __init__(self, specs):
        self.specs = specs
        self.started = []
        self.stopped = 0
        self.touched = 0

    async def start(self, room, spec):
        self.started.append(spec)
        return {"running": True}

    async def stop(self):
        self.stopped += 1
        return {"stopped": True}

    async def touch(self, window_s):
        self.touched += 1

    def get_room(self, room_id):
        return SimpleNamespace(id=room_id)

    def load_effects(self):
        return self.specs

    def ceiling_s(self):
        return 180.0


def _stub_spec():
    from spectra.services.room_effects import RoomEffectSpec
    return RoomEffectSpec(room_id="living", name="Pulse", kind="stub_pulse",
                          depth=0.5)


def test_a_stub_room_effect_is_triggerable_through_the_one_entry_point(room, monkeypatch):
    stub = StubRunner([_stub_spec()])
    monkeypatch.setattr(show_actions, "room_effect_runner", stub)

    async def go():
        run = await show_actions.fire([A("room_effect", effect="pulse",
                                         params={"depth": 0.9}, duration_s=0.3)],
                                      name="t")
        assert run["steps"][0]["status"] == "applied"
        assert show_store.state().room_effect["name"] == "Pulse"
        await asyncio.sleep(0.6)
        return run
    asyncio.run(go())
    assert stub.started[0].kind == "stub_pulse"
    assert stub.started[0].depth == 0.9               # override, this run only
    assert stub.touched >= 1                          # the hold kept alive
    assert stub.stopped == 1                          # stopped after its time
    assert show_store.state().room_effect is None
    assert "Pulse" in {e["name"] for e in show_actions.catalogue()["room_effects"]}


def test_room_effect_overrides_are_validated_by_the_effects_own_model(room, monkeypatch):
    monkeypatch.setattr(show_actions, "room_effect_runner", StubRunner([_stub_spec()]))
    with pytest.raises(show_actions.ActionError, match="Room effect"):
        show_actions.validate("room_effect", {"effect": "Pulse", "params": {"depth": 5}})
    with pytest.raises(show_actions.ActionError, match="no room effect"):
        show_actions.validate("room_effect", {"effect": "Nope"})


def test_end_show_stops_the_shows_room_effect(room, monkeypatch):
    stub = StubRunner([_stub_spec()])
    monkeypatch.setattr(show_actions, "room_effect_runner", stub)

    async def go():
        await show_actions.fire([A("room_effect", effect="Pulse", duration_s=60)], name="t")
        return await show_actions.end_show()
    report = asyncio.run(go())
    assert report["room_effect_stopped"] and stub.stopped == 1


def _tick_recording_order(room, reason):
    """One supervisor pass from a stack that just came up, with `reason` as
    the room's refusal; returns the order suspend/repush ran in."""
    show_output._was_live = False
    room.gate["reason"] = reason
    order = []
    real_suspend, real_repush = device_output.suspend, show_output.repush
    import unittest.mock as m
    with m.patch.object(device_output, "suspend", side_effect=lambda on, scope=None: (order.append(("suspend", on)), real_suspend(on, scope=scope))), \
         m.patch.object(show_output, "repush", side_effect=lambda: (order.append(("repush",)), real_repush())[1]):
        show_output.tick()
    return order


def test_the_supervisor_suspends_the_layer_before_it_repushes(room):
    """A quiet take / night run brings the stack up with the show forbidden:
    a saved hold may be re-pushed, but the layer is suspended in the SAME
    pass, before anything else, so a held Steady never lights a capture.

    The no-refusal pass first is the control that keeps this honest: the
    suspension must come from the room's refusal (the fixture's night run),
    never from some other check that refuses on its own — the real ownership
    read refuses in this fixture, so a supervisor that ignored refusal()
    would suspend here too and this test would pass for the wrong reason."""
    fire([A("device_state", target={"kind": "fixture", "id": "tv"}, state="steady")])
    order = _tick_recording_order(room, None)
    assert order[0] == ("suspend", False) and ("repush",) in order
    assert not device_output.suspended()

    order = _tick_recording_order(room, "a night run is in progress")
    assert order[0] == ("suspend", True) and ("repush",) in order
    assert device_output.suspended()


# ── house lighting actions ──────────────────────────────────────────────────
# ("Turn on house mode" / "Turn house lighting off" / "Turn house lighting
# on" — spectra/services/house.py is the binding statement for set_mode/
# set_enabled; these go through the real house_store so an unknown mode is
# a real refusal, but house.set_mode/set_enabled themselves are faked —
# the StubRunner precedent above — since house.tick()'s own fixture/scene/
# Hue machinery is proven in tests/test_house_phase4.py, not here.)

def _house_fakes(monkeypatch, *, enabled: bool):
    from spectra.services import house, house_store
    calls = {"set_mode": [], "set_enabled": []}
    state = {"enabled": enabled}

    def house_enabled():
        return state["enabled"]

    async def set_enabled(v):
        state["enabled"] = bool(v)
        calls["set_enabled"].append(bool(v))
        return {"status": "applied"}

    async def set_mode(*, mode=None, source="spectra", glide_s=None, **kw):
        calls["set_mode"].append({"mode": mode, "source": source, "glide_s": glide_s})
        target = house_store.find_mode(mode) if mode else None
        if target is None:
            return {"status": "unknown_mode", "mode": mode,
                    "reason": f"no house mode called {mode!r}"}
        return {"status": "applied"}

    monkeypatch.setattr(house, "house_enabled", house_enabled)
    monkeypatch.setattr(house, "set_enabled", set_enabled)
    monkeypatch.setattr(house, "set_mode", set_mode)
    return calls, state


def _a_house_mode():
    from spectra.models.house_mode import HouseMode
    from spectra.services import house_store
    return house_store.put_mode(HouseMode(name="Evening"))


def test_house_mode_on_switches_on_when_off_and_selects(room, monkeypatch):
    mode = _a_house_mode()
    calls, _state = _house_fakes(monkeypatch, enabled=False)
    run = fire([A("house_mode_on", mode=mode.id, glide_s=12.0)])
    assert run["steps"][0]["status"] == "applied"
    assert "switched house lighting on" in run["steps"][0]["detail"]
    assert "Evening" in run["steps"][0]["detail"]
    assert calls["set_enabled"] == [True]
    assert calls["set_mode"] == [{"mode": mode.id, "source": "light-show", "glide_s": 12.0}]


def test_house_mode_on_leaves_an_already_on_switch_alone(room, monkeypatch):
    mode = _a_house_mode()
    calls, _state = _house_fakes(monkeypatch, enabled=True)
    run = fire([A("house_mode_on", mode=mode.name)])
    assert run["steps"][0]["status"] == "applied"
    assert "switched house lighting on" not in run["steps"][0]["detail"]
    assert calls["set_enabled"] == []


def test_house_mode_on_refuses_an_unknown_mode(room, monkeypatch):
    _house_fakes(monkeypatch, enabled=True)
    run = fire([A("house_mode_on", mode="no-such-mode")])
    assert run["steps"][0]["status"] == "failed"
    assert "no house mode" in run["steps"][0]["detail"]
    with pytest.raises(show_actions.ActionError, match="no house mode"):
        show_actions.validate("house_mode_on", {"mode": "no-such-mode"})


def test_house_lighting_off_calls_the_switch(room, monkeypatch):
    calls, _state = _house_fakes(monkeypatch, enabled=True)
    run = fire([A("house_lighting_off")])
    assert run["steps"][0]["status"] == "applied"
    assert calls["set_enabled"] == [False]


def test_house_lighting_off_is_a_no_op_when_already_off(room, monkeypatch):
    calls, _state = _house_fakes(monkeypatch, enabled=False)
    run = fire([A("house_lighting_off")])
    assert run["steps"][0]["status"] == "skipped"
    assert calls["set_enabled"] == []


def test_house_lighting_on_calls_the_switch(room, monkeypatch):
    calls, _state = _house_fakes(monkeypatch, enabled=False)
    run = fire([A("house_lighting_on")])
    assert run["steps"][0]["status"] == "applied"
    assert calls["set_enabled"] == [True]


def test_house_lighting_on_is_a_no_op_when_already_on(room, monkeypatch):
    calls, _state = _house_fakes(monkeypatch, enabled=True)
    run = fire([A("house_lighting_on")])
    assert run["steps"][0]["status"] == "skipped"
    assert calls["set_enabled"] == []


def test_house_actions_are_refused_with_a_reason_when_the_show_may_not_act(room, monkeypatch):
    mode = _a_house_mode()
    calls, _state = _house_fakes(monkeypatch, enabled=False)
    room.gate["reason"] = "the room is released"
    run = fire([A("house_mode_on", mode=mode.id), A("house_lighting_off")])
    assert all(s["status"] == "refused" and "released" in s["detail"] for s in run["steps"])
    assert calls["set_enabled"] == [] and calls["set_mode"] == []


def test_house_mode_on_preview_shows_the_change_without_writing(room, monkeypatch):
    mode = _a_house_mode()
    calls, _state = _house_fakes(monkeypatch, enabled=True)
    out = show_actions.preview([A("house_mode_on", mode=mode.id)])
    assert "problem" not in out[0]
    assert calls["set_mode"] == [] and calls["set_enabled"] == []


def test_a_saved_set_with_house_actions_validates_and_dry_runs(room, monkeypatch):
    """The whole action-set path — validate_set/conflicts/preview — never
    chokes on the new kinds, the same proof test_preview_writes_nothing
    gives display_mode."""
    mode = _a_house_mode()
    calls, _state = _house_fakes(monkeypatch, enabled=False)
    actions = [A("house_mode_on", mode=mode.id, glide_s=5.0),
               A("house_lighting_off")]
    s = show_store.put_set(ActionSet(name="House demo", actions=actions))
    assert show_actions.validate_set(s.actions) == []
    assert show_actions.conflicts(s.actions) == []
    out = show_actions.preview(s.actions)
    assert len(out) == 2 and all("problem" not in row for row in out)
    assert calls["set_mode"] == [] and calls["set_enabled"] == [], \
        "a preview/dry-run must write nothing"


def test_house_mode_on_then_end_show_restores_the_switch_and_prior_mode(room, monkeypatch):
    """His own contract (show-actions help, "End show puts it back") must
    hold for house lighting too: firing "Turn on house mode" from off, with
    some other mode already his pick, leaves End show putting BOTH the
    switch and the prior mode back."""
    from spectra.models.house_mode import HouseMode
    from spectra.services import house, house_store
    evening = _a_house_mode()
    standard = house_store.put_mode(HouseMode(name="Standard"))
    st = house_store.state()
    st.mode_id, st.manual, st.source = standard.id, True, "spectra"
    house_store.save_state()

    calls, state = _house_fakes(monkeypatch, enabled=False)

    async def set_mode(*, mode=None, source="spectra", glide_s=None, clear=False, **kw):
        calls["set_mode"].append({"mode": mode, "source": source, "clear": clear})
        s = house_store.state()
        if clear:
            s.mode_id, s.manual, s.source = None, True, source
            house_store.save_state()
            return {"status": "cleared"}
        target = house_store.find_mode(mode) if mode else None
        if target is None:
            return {"status": "unknown_mode", "mode": mode,
                    "reason": f"no house mode called {mode!r}"}
        s.mode_id, s.manual, s.source = target.id, source != "ha", source
        house_store.save_state()
        return {"status": "applied"}
    monkeypatch.setattr(house, "set_mode", set_mode)

    run = fire([A("house_mode_on", mode=evening.id)])
    assert run["steps"][0]["status"] == "applied"
    assert state["enabled"] is True
    assert house_store.state().mode_id == evening.id

    report = asyncio.run(show_actions.end_show())
    assert state["enabled"] is False
    assert house_store.state().mode_id == standard.id
    assert "house lighting" in report["restored"]
    assert "house mode" in report["restored"]
    assert show_store.state().baselines == {}
