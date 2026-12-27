"""A NIGHT RUN MUST NOT LIFT THE HOUSE MODE (HOUS-372-7 item 1).

The quiet redarken (HOUS-319-1, option 3) never takes the room: it puts
SPECTRA's engine on paper over a room SPECTRA KEEPS, darkens only the
fixtures the night measures, and hands their own effects back on the way
out. Everything else in the house is supposed to go on wearing exactly
what the house mode gives it.

WHAT THE 2026-12-25 REHEARSAL FOUND INSTEAD. `house.gate()` asked
`show_output.ownership_refusal()` BEFORE it asked about the night, and a
redarken makes ownership answer "SPECTRA's engine is on paper" — so the
gate said REFUSED for the length of the night, `_tick_locked()` took the
refused branch into `_go_inactive()`, and `_let_go()` called
`set_base({}, {})`. That lifts EVERY house-mode level and EVERY
switched-off state in the house at once. On the real lights the crystal
ran about 2,300 mA against Evening's 1,250 for 30 s, and on a real night a
fixture the mode holds OFF could come on in a sleeping house.

WHY THE EXISTING PROOF MISSED IT. `tests/test_night_held_dark.py::
test_the_house_gate_stands_down_from_the_snapshot_alone` asks `gate()`
with the engine still LIVE and `ownership_refusal` monkeypatched to None,
which is the one arrangement in which the old order could not go wrong.
Every test here calls the REAL `engine.go_dark()` first — the same call
`night_held_dark.darken()` makes — and then drives a REAL `house.tick()`
through the REAL gate, reading the mode's look back off the per-device
output layer where the current actually lives.
"""
from __future__ import annotations

import asyncio

import pytest

from spectra.models.house_mode import (FixtureHook, HouseMode, HouseTarget,
                                       HueLook)


def _run(coro):
    return asyncio.run(coro)


class _FakeExecutor:
    mode = "facade"

    def __init__(self):
        self.glides: list = []
        self.jumps: list = []

    async def glide(self, vid, effect_type, params, duration):
        self.glides.append((vid, effect_type, dict(params), duration))

    async def jump(self, vid, effect_type, params):
        self.jumps.append((vid, effect_type, dict(params)))


class _FakeConductor:
    def __init__(self):
        self.scene = None
        self.virtuals: dict = {}
        self.executor = _FakeExecutor()

    def on_surge(self, changes):
        pass

    def rebaseline(self, scene, virtuals):
        self.scene = scene
        self.virtuals = virtuals


class _FakeHost:
    """Enough of an `FxHost` for the house layer's two reads of one
    (`resting_caps`'s `key in host.devices`, `_switchable`'s type lookup).
    `live.host` being non-None is also what makes `live.active` — and so
    the REAL `show_output.ownership_refusal()` — believe the live stack is
    up, which this file needs because the whole finding is about what that
    function answers."""
    devices: dict = {}


class _Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture
def room(tmp_path, monkeypatch):
    """A room SPECTRA holds with the engine live and a house mode driving —
    the ordinary resting state a night run arrives into. THE GATE IS THE
    REAL ONE: this file exists to prove what it answers, so nothing here
    patches `house.gate`, `show_output.ownership_refusal` or
    `show_output.standdown_reason`."""
    from fx import light_ownership as lo
    from spectra import config as scfg
    from spectra.services import engine, house, show_output
    from spectra.services.fx_executor import FacadeExecutor
    from spectra.services.live_host import live

    # The authoring stores this file never authors into, pointed at tmp:
    # `_apply_scene_and_colour` reads room controls and the colour cards on
    # every entry, and his real storage/ is never a test's to read
    # (AGENTS.md: "No live access from tests, ever").
    monkeypatch.setattr(scfg, "SCENES_FILE", tmp_path / "scenes.json")
    monkeypatch.setattr(scfg, "ROOM_CONTROLS_FILE", tmp_path / "room_controls.json")
    monkeypatch.setattr(scfg, "ROOM_COLOR_FILE", tmp_path / "room_color.json")
    monkeypatch.setattr(scfg, "COLOR_SETS_FILE", tmp_path / "color_sets.json")

    # SPECTRA owns the lights and the live stack is up — both halves of the
    # real `ownership_refusal()` that are NOT the engine, so the engine is
    # the only thing left for `go_dark()` to change.
    lo._save(lo.OwnershipRecord(owner=lo.SPECTRA))
    monkeypatch.setattr(live, "host", _FakeHost(), raising=False)

    cond = _FakeConductor()
    clock = _Clock()
    hue_syncs: list = []

    async def fire_scene(scene_id, **kw):
        raise AssertionError("no mode here carries a scene")

    async def apply_set(card, glide_ms):
        raise AssertionError("no mode here carries a colour set")

    async def sync_hue():
        hue_syncs.append(house.hue_directive())

    house.deps = house.Deps(
        playing=lambda: False, fire_scene=fire_scene, apply_set=apply_set,
        conductor=lambda: cond, sync_hue=sync_hue,
        active_set_id=lambda: None, clock=clock)

    targets = {("category", "Matrix"): ["dev-crystal"],
               ("fixture", "dev-sconce"): ["dev-sconce"],
               ("everything", None): ["dev-crystal", "dev-sconce"]}

    def resolve_target(t):
        key = (t.get("kind", "everything"), t.get("id"))
        devs = targets.get(key, [])
        return devs, ([] if devs else [f"no {key}"])
    monkeypatch.setattr(show_output, "resolve_target", resolve_target)
    monkeypatch.setattr(show_output, "device_label", lambda d: d)

    # The per-device output layer on the SAME clock the house runs on, so
    # `level_set_at` below is a readable instant rather than a wall time:
    # it is how `test_the_mode_is_back_on_the_room_after_the_night` asks
    # whether the mode's look ever came OFF, not merely whether something
    # put it back.
    from fx import device_output
    device_output.set_clock(clock)

    grant = lo.mint_activation_grant(lo.SPECTRA)
    engine.go_live(FacadeExecutor(), grant)
    assert engine.is_live_now() is True, "the room this file starts from"
    assert house.gate() == (None, None), "the layer may act before the night"

    class R:
        pass
    r = R()
    r.house, r.clock, r.hue_syncs, r.engine = house, clock, hue_syncs, engine
    yield r
    device_output.reset_clock()
    engine.go_dark()


def _mode(name="Evening") -> HouseMode:
    """His Evening shape, reduced to the three facts this file reads back: a
    DIMMED fixture, a fixture the mode holds OFF, and a HELD Hue area."""
    from spectra.services import house_store
    return house_store.put_mode(HouseMode(
        name=name, music="ignore",
        fixtures=[
            FixtureHook(target=HouseTarget(kind="category", id="Matrix"),
                        level=12),
            FixtureHook(target=HouseTarget(kind="fixture", id="dev-sconce"),
                        off=True),
        ],
        hue=[HueLook(area="dining-hues", look="hold", kelvin=2700,
                     brightness=40)]))


def _rest(room) -> None:
    """Enter the mode and let its glide finish, so every assertion below
    reads a landed look rather than one mid-fade."""
    _run(room.house.set_mode(mode="Evening", source="spectra"))
    room.clock.now += 60.0
    _run(room.house.tick())


def _night_starts(room) -> None:
    """EXACTLY WHAT `night_held_dark.darken()` DOES TO THESE TWO FACTS: the
    redarken's own snapshot lands, and the REAL `engine.go_dark()` puts the
    engine on paper. Nothing else about a night is needed — these are the
    two things `house.gate()` reads."""
    from spectra.services import night_held_dark, show_output
    night_held_dark.save_snapshot(run_id="house-gate-test")
    room.engine.go_dark()
    assert show_output.ownership_refusal(), (
        "the premise of the whole finding: a redarken makes ownership read "
        "refused, because the engine is on paper")


def _night_ends(room) -> None:
    """And what `restore()` plus the night's terminal stamp do: the engine
    goes back live on a fresh grant and the snapshot is gone."""
    from fx import light_ownership as lo
    from spectra.services import night_held_dark
    from spectra.services.fx_executor import FacadeExecutor
    night_held_dark.clear_snapshot()
    night_held_dark._active = None
    night_held_dark._redarken_run_id = None
    room.engine.go_live(FacadeExecutor(), lo.mint_activation_grant(lo.SPECTRA))


# ── the gate itself ────────────────────────────────────────────────────────

def test_the_gate_answers_standby_for_a_night_before_it_asks_ownership(room):
    """ITEM 1, at the one line that decides it. With the engine on paper
    the old order answered ("refused", "SPECTRA's engine is on paper") and
    sent the layer down `_go_inactive`; a night is a STANDBY — the one
    branch that writes nothing AND leaves the base installed."""
    _mode()
    _rest(room)
    _night_starts(room)
    assert room.house.gate() == ("standby", "a night run is in progress")
    _night_ends(room)
    assert room.house.gate() == (None, None)


def test_a_night_leaves_a_dimmed_fixture_at_the_modes_own_level(room):
    """House measured the crystal at about 2,300 mA against Evening's
    1,250 — a fixture the mode dims to 12 % went to FULL the moment the
    house ticked under the night. Read back at the per-device output
    layer, which is where that current comes from."""
    from fx import device_output
    from spectra.services import show_output
    _mode()
    _rest(room)
    assert show_output.base_snapshot()["levels"] == {"dev-crystal": 0.12}
    assert device_output.target("dev-crystal").level == pytest.approx(0.12)

    _night_starts(room)
    _run(room.house.tick())
    assert room.house.status_dict()["phase"] == "standby"
    assert show_output.base_snapshot()["levels"] == {"dev-crystal": 0.12}, \
        "the night darkens what it measures; it does not lift the base"
    assert device_output.target("dev-crystal").level == pytest.approx(0.12), \
        "a night run must never put a dimmed fixture back to full"


def test_a_night_leaves_a_fixture_the_mode_holds_off_switched_off(room):
    """THE ONE THAT MATTERS AT NIGHT: a light the mode has OFF came on. The
    same `set_base({}, {})` drops the base STATE too, which hands the
    fixture back to the show (`base_state` -> "show") — a lit fixture in a
    sleeping house."""
    from fx import device_output
    from spectra.services import show_output
    _mode()
    _rest(room)
    assert show_output.base_snapshot()["states"] == {"dev-sconce": "dark"}
    assert device_output.target("dev-sconce").state == "dark"

    _night_starts(room)
    _run(room.house.tick())
    assert show_output.base_snapshot()["states"] == {"dev-sconce": "dark"}
    assert device_output.target("dev-sconce").state == "dark", \
        "a fixture the mode holds off must stay off through a night run"


def test_a_night_keeps_a_held_hue_area_held(room):
    """`_go_inactive` also calls `_sync_hue`, and `hue_directive()` answers
    None while the gate reads "refused" (`_live_mode`) — so the refused
    branch let the mode's Hue hold go as well, over the bridge, where no
    redarken ever reaches. Standby keeps it: the mode's look still stands
    during a hold, exactly as it does under a preview."""
    _mode()
    _rest(room)
    held = room.house.hue_directive()
    assert held is not None and held.holds_any
    assert ("dining-hues", "hold", 370, None, 40.0) in held.looks

    _night_starts(room)
    _run(room.house.tick())
    after = room.house.hue_directive()
    assert after is not None and after.holds_any, \
        "a night run must not release the mode's Hue hold"
    assert after.looks == held.looks
    assert room.house.pending_hue_directive() is None, \
        "the hold is not merely PENDING during a night — it still stands"


def test_the_mode_is_back_on_the_room_after_the_night(room):
    """THE WAY OUT, AND THE STANDARD IT IS HELD TO: not "the levels are
    right again by morning" — the old order got that far, by lifting the
    whole mode and then RE-ENTERING it once the night was over — but "they
    never came off". The crystal's base is written ONCE here, by the entry
    before the night, and that same write is still the one standing
    afterwards: `level_set_at` is the entry's own instant on the house's
    clock, and it has not moved. Under the old order it moved twice, once
    to full under the night and once back."""
    from fx import device_output
    from spectra.services import show_output
    _mode()
    _rest(room)
    entered_at = device_output.target("dev-crystal").level_set_at

    _night_starts(room)
    _run(room.house.tick())
    _night_ends(room)
    room.clock.now += 60.0
    _run(room.house.tick())

    assert room.house.gate() == (None, None)
    assert room.house.status_dict()["phase"] == "resting"
    assert show_output.base_snapshot() == {"levels": {"dev-crystal": 0.12},
                                           "states": {"dev-sconce": "dark"},
                                           "colors": {}}
    assert device_output.target("dev-crystal").level == pytest.approx(0.12)
    assert device_output.target("dev-sconce").state == "dark"
    assert device_output.target("dev-crystal").level_set_at == entered_at, \
        "the mode's look was never taken off the room, so nothing was owed"
    d = room.house.hue_directive()
    assert d is not None and d.holds_any
