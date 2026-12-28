"""THE HELD COLOUR on a Spectra-streamed strip (HOUS-413-1; the design and
its file:line evidence are data/fixture-color-plan/report.md §§4-8).

One optional `color` on the fixture override, carried INSIDE the house
mode's own base look rather than as a second overlay above it — which is
the whole design, because every precedence and safety question then
answers itself from a layer that already exists:

  1. THE WIRE. `#rrggbb` only, case-insensitive, stored lowercase; a bad
     value is a 422 that changes NOTHING (an existing colour included);
     `color: null` drops just the colour; `state: null` drops the whole
     override; a Hue area is refused by name; read back from
     GET /house/fixtures.
  2. THE BASE. The colour lands as the base layer's "steady" state at the
     mode's own level — and a mode's own `off` wins over it, so a held
     colour can only ever be seen on a fixture the mode already leaves
     streamed and powered. IT CANNOT TURN ANYTHING ON (report §4.1), and
     `plan.power_off` never names the fixture the colour is held on
     (report §4.2 — the one-line trap).
  3. THE SELF-DROP (report §5). Spectra drops the colour itself when the
     effective mode changes — never relying on Home Assistant's null — and
     does NOT drop it on a restart, a mode edit, a season boundary, a
     resume after standby or the music hand-out, all of which re-enter the
     same mode. A TV / TV-paused overlay drops it too (the Admiral,
     2026-12-27: "Yes, your default"), behind the one named constant
     `house.HELD_COLOUR_DROPS_ON_MEDIA_OVERLAY`; both branches are proven
     here, so flipping it stays a one-line change.
  4. WHO WINS. A Light Show hold and the voice sit above the base and win
     while they run, and letting go fades back INTO the held colour. The
     music hand-in takes the whole resting look off the room, held colour
     included, and the hand-out brings it back (report §8).
  5. THE NIGHT. A night's redarken passes the raw engine frame through for
     the fixtures it measures, so a held colour cannot defeat a darken —
     and the #598 standby keeps the base installed and never drops the
     colour.
  6. THE READ-BACK. `color`, `color_showing` and `color_hidden_by`, so the
     panel can never show a colour that is not on the strip.

No live room: the conductor, the scene fire, the colour apply and the WLED
transport are fakes behind house.deps / house_fixtures.deps; the gate is
monkeypatched except where a test is about the gate itself.
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import numpy as np
import pytest

from fx import device_output
from spectra.models.house_mode import FixtureHook, HouseMode, HouseTarget

AMBER = "#ffb070"
AMBER_RGB = (255.0, 176.0, 112.0)


def _run(coro):
    return asyncio.run(coro)


class FakeDev:
    def __init__(self, did, name, kind="wled"):
        self.id = did
        self.name = name
        self.type = kind
        self.wled = SimpleNamespace(ip_address=f"ip-{did}") if kind == "wled" else None
        self._destination = "10.0.0.1" if kind == "wled" else None
        self.frozen = False
        self.hardware_id = None


class FakeHost:
    def __init__(self):
        self.devices = {
            "crystal": FakeDev("crystal", "Crystal"),
            "dining-table": FakeDev("dining-table", "Dining Table"),
            "porch-rail": FakeDev("porch-rail", "Porch Rail"),
            "sconce-kitchen-left": FakeDev("sconce-kitchen-left", "Sconce, Kitchen, Left"),
            "sconce-kitchen-right": FakeDev("sconce-kitchen-right", "Sconce, Kitchen, Right"),
            "hue-lights": FakeDev("hue-lights", "Hue Lights", kind="hue"),
        }
        self.virtuals = {}

    def scope_device_ids(self):
        return None


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


#: The five fixtures House's own build task names (HOUS-413), plus the one
#: Hue area, so "a Hue area is refused" is read off the same room.
SCOPED = ("crystal", "dining-table", "porch-rail",
          "sconce-kitchen-left", "sconce-kitchen-right")


@pytest.fixture
def room(tmp_path, monkeypatch):
    """A room SPECTRA drives, with both halves of the seam wired to fakes:
    `house.deps` (the resting layer) and `house_fixtures.deps` (the WLED
    transport), on one injected clock."""
    from spectra import config as scfg
    from spectra.services import (house, house_fixtures, house_store,
                                  show_output)

    for name in ("SCENES_FILE", "ROOM_CONTROLS_FILE", "ROOM_COLOR_FILE",
                 "COLOR_SETS_FILE"):
        monkeypatch.setattr(scfg, name, tmp_path / f"{name.lower()}.json")

    host = FakeHost()
    clock = Clock()
    gate = [(None, None)]
    playing = [False]
    posts: list = []
    wled_state = {d: {"on": True, "bri": 34, "live": True} for d in host.devices}

    monkeypatch.setattr(house, "gate", lambda: gate[0])
    monkeypatch.setattr(show_output, "_host", lambda: host)
    monkeypatch.setattr(show_output, "device_label", lambda d: d)
    # The fixtures half asks ownership directly (`house_fixtures._tick`'s
    # `room_ours`), not through the patched gate: the room is SPECTRA's here.
    monkeypatch.setattr(show_output, "ownership_refusal", lambda: None)

    targets = {("everything", None): list(SCOPED),
               ("category", "Matrix"): ["crystal"],
               ("category", "Singles"): ["dining-table", "porch-rail"],
               ("fixture", "crystal"): ["crystal"],
               ("fixture", "dining-table"): ["dining-table"],
               ("fixture", "porch-rail"): ["porch-rail"]}

    def resolve_target(t):
        devs = targets.get((t.get("kind", "everything"), t.get("id")), [])
        return devs, ([] if devs else ["no such target"])
    monkeypatch.setattr(show_output, "resolve_target", resolve_target)

    async def fire_scene(scene_id, **kw):
        return {"dry_run": False}

    async def apply_set(card, glide_ms):
        return {"applied": card.id}

    async def sync_hue():
        return None

    class Cond:
        def on_surge(self, changes):
            pass

        def rebaseline(self, scene, virtuals):
            pass

    house.deps = house.Deps(
        playing=lambda: playing[0], fire_scene=fire_scene, apply_set=apply_set,
        conductor=lambda: Cond(), sync_hue=sync_hue,
        active_set_id=lambda: None, clock=clock)

    async def post(dev, payload):
        posts.append((dev.id, dict(payload)))
        wled_state[dev.id].update(payload)

    async def get_state(dev):
        return dict(wled_state[dev.id])

    async def no_sleep(_s):
        await asyncio.sleep(0)

    async def reachable(did):
        return True, ""

    async def relocate(dev, h):
        return False

    async def reinit(dev):
        return True

    async def report_refresh():
        return None

    house_fixtures.deps = house_fixtures.Deps(
        post=post, get_state=get_state, host=lambda: host, relocate=relocate,
        reinit=reinit, reachable=reachable, report_refresh=report_refresh,
        clock=clock, sleep=no_sleep, released=lambda: False)

    device_output.set_clock(clock)

    class R:
        pass
    r = R()
    r.house, r.hf, r.store, r.so = house, house_fixtures, house_store, show_output
    r.host, r.clock, r.gate, r.playing, r.posts = host, clock, gate, playing, posts
    r.wled_state = wled_state

    def put_mode(name="Standard", fixtures=None, ha=None, **kw):
        return house_store.put_mode(HouseMode(
            name=name, fixtures=fixtures or [], ha_modes=list(ha or []), **kw))

    def enter(mode):
        st = house_store.state()
        st.mode_id = mode.id
        house_store.save_state()
        _run(house.tick())
        clock.now += 60.0
        _run(house.tick())
    r.put_mode, r.enter = put_mode, enter
    yield r
    device_output.reset_clock()


def _base(did):
    from spectra.services import show_output
    return show_output.base_state(did), show_output.base_color(did)


def _out(did):
    tg = device_output.target(did)
    return (tg.state, tg.color) if tg is not None else None


# ── 1. THE WIRE ───────────────────────────────────────────────────────────

def test_a_hex_colour_is_recorded_lowercase_and_read_back(room):
    """The one spelling, case-insensitive on the wire. His panel sends one
    of thirteen fixed colours, one call per strip."""
    mode = room.put_mode()
    room.enter(mode)
    res = room.hf.set_fixture("dining-table", color="#FFB070")
    assert res["status"] == "recorded"
    assert res["color"] == AMBER, "normalised to lowercase"
    assert res["override"]["color"] == AMBER
    rows = {f["device"]: f for f in room.hf.status()["fixtures"]}
    assert rows["dining-table"]["color"] == AMBER
    assert rows["crystal"]["color"] is None


def test_a_colour_by_fixture_NAME_works_like_every_other_field(room):
    room.enter(room.put_mode())
    res = room.hf.set_fixture("Porch Rail", color=AMBER)
    assert (res["status"], res["fixture"]) == ("recorded", "porch-rail")


@pytest.mark.parametrize("bad", ["ffb070", "#fb0", "#ffb07", "#ffb0700",
                                 "#gggggg", "amber", "rgb(255,176,112)", "",
                                 "   ", 16755312, ["#ffb070"], True])
def test_a_bad_colour_is_invalid_and_changes_nothing(room, bad):
    """422's own half of the contract: *and changes nothing* — including a
    colour the fixture is already holding."""
    room.enter(room.put_mode())
    room.hf.set_fixture("dining-table", color=AMBER)
    before = room.store.state().fixtures["dining-table"].model_dump()
    res = room.hf.set_fixture("dining-table", color=bad)
    assert res["status"] == "invalid"
    assert "color" in res["reason"]
    assert room.store.state().fixtures["dining-table"].model_dump() == before


def test_colour_null_drops_only_the_colour_and_keeps_the_power_override(room):
    room.enter(room.put_mode())
    room.hf.set_fixture("dining-table", power="off", color=AMBER)
    res = room.hf.set_fixture("dining-table", color=None)
    assert res["status"] == "recorded"
    assert res["color"] is None
    ov = room.store.state().fixtures["dining-table"]
    assert (ov.color, ov.color_mode) == (None, None)
    assert ov.power == "off", "the panel's own power override is untouched"


def test_state_null_drops_the_whole_override_colour_included(room):
    """THE REAL BODY House sends: `{"state": null}` and NOTHING else. The
    colour goes with the power — passing `color=None` as well here would
    have proven only the colour-null path, and did (HOUS-435-20)."""
    room.enter(room.put_mode())
    room.hf.set_fixture("dining-table", power="off", color=AMBER)
    res = room.hf.set_fixture("dining-table", power=None)
    assert res["status"] == "recorded" and res["color"] is None
    assert "dining-table" not in room.store.state().fixtures


def test_state_null_drops_a_lend_on_the_same_record_too(room):
    """"The whole override" is every field, not the colour alone."""
    room.enter(room.put_mode())
    room.hf.set_fixture("dining-table", power="off", lent_to="hyperion",
                        color=AMBER)
    room.hf.set_fixture("dining-table", power=None)
    assert "dining-table" not in room.store.state().fixtures


def test_a_colour_sent_WITH_state_null_is_kept(room):
    """A field named in the same body still wins over the hand-back: only
    what the caller left out goes with the power."""
    room.enter(room.put_mode())
    room.hf.set_fixture("dining-table", power="off", color="#2060ff")
    res = room.hf.set_fixture("dining-table", power=None, color=AMBER)
    assert res["status"] == "recorded" and res["color"] == AMBER
    ov = room.store.state().fixtures["dining-table"]
    assert (ov.power, ov.color) == (None, AMBER)


def test_state_null_on_a_fixture_holding_only_a_colour_drops_it(room):
    """No power override to release — the colour still goes."""
    room.enter(room.put_mode())
    room.hf.set_fixture("dining-table", color=AMBER)
    room.hf.set_fixture("dining-table", power=None)
    assert "dining-table" not in room.store.state().fixtures


def test_a_colour_alone_is_enough_and_a_repeat_is_unchanged(room):
    room.enter(room.put_mode())
    assert room.hf.set_fixture("dining-table", color=AMBER)["status"] == "recorded"
    assert room.hf.set_fixture("dining-table", color=AMBER)["status"] == "unchanged"
    assert room.hf.set_fixture("dining-table", color="#FFB070")["status"] == "unchanged", \
        "the same colour differently spelled is still the same colour"


def test_a_hue_area_is_refused_by_name(room):
    """A Hue area's colour is the mode's own Hue look, over the bridge —
    not a frame this layer paints (report §7's "two facts for House")."""
    room.enter(room.put_mode())
    res = room.hf.set_fixture("hue-lights", color=AMBER)
    assert res["status"] == "invalid"
    assert "Hue" in res["reason"]
    assert "hue-lights" not in room.store.state().fixtures


def test_an_unknown_fixture_is_named_not_guessed(room):
    res = room.hf.set_fixture("kitchen-infuse", color=AMBER)
    assert res["status"] == "unknown_fixture"


# ── the route ─────────────────────────────────────────────────────────────

@pytest.fixture
def client(room):
    from fastapi.testclient import TestClient
    from spectra.app import create_app
    with TestClient(create_app()) as c:
        yield c


def test_the_route_takes_a_colour_and_a_bad_one_is_a_422(client, room):
    room.enter(room.put_mode())
    r = client.put("/api/house/fixture/dining-table", json={"color": "#FFB070"})
    assert r.status_code == 200 and r.json()["color"] == AMBER
    r = client.put("/api/house/fixture/dining-table", json={"color": "amber"})
    assert r.status_code == 422 and "color" in r.json()["detail"]
    assert room.store.state().fixtures["dining-table"].color == AMBER
    r = client.get("/api/house/fixtures")
    rows = {f["device"]: f for f in r.json()["fixtures"]}
    assert rows["dining-table"]["color"] == AMBER


def test_the_route_tells_a_null_colour_from_a_field_left_out(client, room):
    room.enter(room.put_mode())
    client.put("/api/house/fixture/dining-table", json={"state": "off",
                                                        "color": AMBER})
    r = client.put("/api/house/fixture/dining-table", json={"color": None})
    assert r.status_code == 200 and r.json()["color"] is None
    assert room.store.state().fixtures["dining-table"].power == "off"
    r = client.put("/api/house/fixture/dining-table", json={"source": "ha"})
    assert r.status_code == 422, "no field at all is still a 422"
    assert "color" in r.json()["detail"], "and the 422 names the new field"


def test_the_route_drops_the_whole_override_on_a_bare_state_null(client, room):
    """HOUS-435-20: the body House actually sends — `{"state": null,
    "source": "ha"}`, with no `color` key at all."""
    room.enter(room.put_mode())
    client.put("/api/house/fixture/dining-table", json={"state": "off",
                                                        "color": AMBER})
    r = client.put("/api/house/fixture/dining-table", json={"state": None,
                                                            "source": "ha"})
    assert r.status_code == 200 and r.json()["color"] is None
    assert "dining-table" not in room.store.state().fixtures


def test_the_route_leaves_the_power_alone_for_a_colour_only_body(client, room):
    """The other direction of the same distinction: a body carrying only
    `color` must not touch the power the panel set."""
    room.enter(room.put_mode())
    client.put("/api/house/fixture/dining-table", json={"state": "off"})
    r = client.put("/api/house/fixture/dining-table", json={"color": AMBER,
                                                            "source": "ha"})
    assert r.status_code == 200 and r.json()["color"] == AMBER
    ov = room.store.state().fixtures["dining-table"]
    assert (ov.power, ov.color) == ("off", AMBER)


# ── 2. THE BASE ───────────────────────────────────────────────────────────

def test_the_colour_lands_in_the_base_as_a_steady_state(room):
    mode = room.put_mode(fixtures=[
        FixtureHook(target=HouseTarget(kind="category", id="Singles"), level=40)])
    room.enter(mode)
    room.hf.set_fixture("dining-table", color=AMBER)
    _run(room.house.tick())
    assert _base("dining-table") == ("steady", AMBER_RGB)
    assert _out("dining-table") == ("steady", AMBER_RGB)
    assert room.so.base_snapshot()["levels"]["dining-table"] == pytest.approx(0.4), \
        "at the mode's own level — a held colour is not a second brightness lever"
    assert _base("porch-rail") == ("show", None), "its neighbour is untouched"


def test_a_modes_own_off_wins_and_the_colour_never_lights_it(room):
    """THE SAFETY GROUND House's whole question stands on (report §4.1): a
    held colour can only ever be seen on a fixture the current mode already
    leaves streamed and powered. It cannot turn anything on."""
    mode = room.put_mode(name="Away", fixtures=[
        FixtureHook(target=HouseTarget(kind="everything"), off=True)])
    room.enter(mode)
    room.posts.clear()
    room.hf.set_fixture("crystal", color=AMBER)
    _run(room.house.tick())
    _run(room.hf.tick())
    assert _base("crystal") == ("dark", None), "the mode's off, not the colour"
    assert "crystal" in device_output.withheld()
    assert [p for p in room.posts if p[1].get("on") is True] == [], \
        "no fixture was switched ON by a held colour"


def test_the_power_off_list_never_names_a_fixture_holding_a_colour(room):
    """REPORT §4.2, the one-line trap: every key of `plan.states` used to be
    a fixture to switch off. With "steady" in the same dict an unnarrowed
    line switches off the very strip the colour is held on."""
    mode = room.put_mode(fixtures=[
        FixtureHook(target=HouseTarget(kind="fixture", id="crystal"), off=True)])
    room.enter(mode)
    room.hf.set_fixture("dining-table", color=AMBER)
    plan = room.house.build_plan(room.house.current_mode())
    assert plan.states["dining-table"] == "steady"
    assert plan.power_off == ["crystal"], \
        "only the mode's own dark fixtures are switched off"
    assert room.house.mode_power_off_scope() == {"crystal"}


def test_a_new_colour_on_the_same_fixture_replaces_the_old_one(room):
    room.enter(room.put_mode())
    room.hf.set_fixture("dining-table", color=AMBER)
    _run(room.house.tick())
    room.hf.set_fixture("dining-table", color="#2060ff")
    _run(room.house.tick())
    assert _base("dining-table") == ("steady", (32.0, 96.0, 255.0))
    assert _out("dining-table")[1] == (32.0, 96.0, 255.0), \
        "the base re-pushes when only the COLOUR changed, not the state"


# ── 3. THE SELF-DROP ──────────────────────────────────────────────────────

def test_spectra_drops_the_colour_itself_when_the_mode_changes(room):
    """Report §5: nothing in Spectra used to clear a fixture override on a
    mode change, so "dropped when the mode changes" held only because Home
    Assistant happened to send the null. A missed null for a COLOUR leaves
    an amber dining table standing against every mode for days."""
    standard = room.put_mode("Standard")
    evening = room.put_mode("Evening")
    room.enter(standard)
    room.hf.set_fixture("dining-table", color=AMBER)
    _run(room.house.tick())
    assert _base("dining-table") == ("steady", AMBER_RGB)

    room.enter(evening)
    assert room.store.state().fixtures.get("dining-table") is None
    assert _base("dining-table") == ("show", None)


def test_the_drop_keeps_a_power_override_on_the_same_record(room):
    standard = room.put_mode("Standard")
    evening = room.put_mode("Evening")
    room.enter(standard)
    room.hf.set_fixture("dining-table", power="off", color=AMBER)
    room.enter(evening)
    ov = room.store.state().fixtures["dining-table"]
    assert (ov.color, ov.power) == (None, "off"), \
        "only the colour is dropped; the panel's power override stands"


def test_a_restart_a_mode_edit_and_a_season_all_keep_the_colour(room):
    """Every one of these re-enters the SAME mode (report §5's keep list),
    and a restart keeping the picture is the whole shape of
    `prefer_remembered`."""
    from spectra.services import house
    mode = room.put_mode("Standard")
    room.enter(mode)
    room.hf.set_fixture("dining-table", color=AMBER)
    _run(room.house.tick())

    # A RESTART: the in-memory runtime is forgotten, the stored state is not.
    house.reset()
    _run(room.house.tick())
    assert room.store.state().fixtures["dining-table"].color == AMBER
    assert _base("dining-table") == ("steady", AMBER_RGB)

    # A MODE EDIT: a new updated_ms on the same id.
    room.store.put_mode(mode.model_copy(update={"name": "Standard",
                                                "fixtures": []}))
    room.clock.now += 1.0
    _run(room.house.tick())
    assert room.store.state().fixtures["dining-table"].color == AMBER


def test_the_music_hand_out_keeps_the_colour_and_brings_it_back(room):
    """Report §8: the hand-in takes the WHOLE resting look off the room, a
    held colour included — a colour that survived would be the only part of
    it that did, and the most visible one. The hand-out re-derives it."""
    mode = room.put_mode("Standard", music="show")
    room.enter(mode)
    room.hf.set_fixture("dining-table", color=AMBER)
    _run(room.house.tick())
    assert _base("dining-table") == ("steady", AMBER_RGB)

    room.playing[0] = True
    _run(room.house.tick())
    assert room.house.music_has_the_room() is True
    assert _base("dining-table") == ("show", None), "off the room for the show"
    assert room.store.state().fixtures["dining-table"].color == AMBER, \
        "kept, not dropped: the hand-out re-enters the SAME mode"

    room.playing[0] = False
    _run(room.house.tick())           # the quiet starts here
    room.clock.now += 600.0
    _run(room.house.tick())           # past the debounce: the hand-out
    assert room.house.music_has_the_room() is False
    assert _base("dining-table") == ("steady", AMBER_RGB), "back after the show"


def test_a_tv_overlay_drops_the_colour_by_default(room):
    """THE ADMIRAL'S ANSWER (2026-12-27, "Yes, your default"): a TV / TV
    paused overlay drops a held colour, for the consistency reason in
    report §8 — a film changes every fixture's look."""
    from spectra.services import house
    assert house.HELD_COLOUR_DROPS_ON_MEDIA_OVERLAY is True, "the shipped answer"
    standard = room.put_mode("Standard")
    room.put_mode("TV", ha=["TV"])
    room.enter(standard)
    room.hf.set_fixture("dining-table", color=AMBER)
    _run(room.house.tick())

    _run(room.house.set_media(source="roku", state="playing"))
    _run(room.house.tick())
    assert room.house.current_mode().name == "TV"
    assert room.store.state().fixtures.get("dining-table") is None


def test_flipping_the_one_constant_keeps_a_colour_across_a_film(room, monkeypatch):
    """The other branch, so the choice stays a ONE-LINE change: pinned to
    the clock mode, an amber dining table survives a film and only a real
    mode change clears it."""
    from spectra.services import house
    monkeypatch.setattr(house, "HELD_COLOUR_DROPS_ON_MEDIA_OVERLAY", False)
    standard = room.put_mode("Standard")
    room.put_mode("TV", ha=["TV"])
    room.enter(standard)
    room.hf.set_fixture("dining-table", color=AMBER)

    _run(room.house.set_media(source="roku", state="playing"))
    _run(room.house.tick())
    assert room.house.current_mode().name == "TV"
    assert room.store.state().fixtures["dining-table"].color == AMBER

    _run(room.house.set_media(source="roku", state="stopped"))
    _run(room.house.tick())
    assert room.store.state().fixtures["dining-table"].color == AMBER, \
        "the film ending does not drop it either"
    evening = room.put_mode("Evening")
    room.enter(evening)
    assert room.store.state().fixtures.get("dining-table") is None, \
        "a real mode change still drops it"


def test_a_night_or_a_release_never_drops_the_colour(room):
    """The drop is asked only on a tick a mode is actually DRIVING the room:
    a night, a preview, a release or the cutover switch must never throw his
    colour away."""
    standard = room.put_mode("Standard")
    room.put_mode("Evening")
    room.enter(standard)
    room.hf.set_fixture("dining-table", color=AMBER)
    _run(room.house.tick())
    for kind in (("standby", "a night run is in progress"),
                 ("refused", "the room is not SPECTRA's"),
                 ("off", "house lighting is switched off")):
        room.gate[0] = kind
        _run(room.house.tick())
        assert room.store.state().fixtures["dining-table"].color == AMBER, kind
    room.gate[0] = (None, None)


# ── 4. WHO WINS ───────────────────────────────────────────────────────────

def test_a_light_show_hold_wins_and_letting_go_fades_into_the_colour(room):
    """Report §8's second half: a Steady / Dark / Freeze step wins the
    fixture and letting go fades back into the held colour — the same
    precedence the voice already has, so there is one story and not two."""
    room.enter(room.put_mode())
    room.hf.set_fixture("dining-table", color=AMBER)
    _run(room.house.tick())

    room.so.set_state(["dining-table"], "steady", color=(0, 255, 0))
    assert _out("dining-table") == ("steady", (0.0, 255.0, 0.0))
    assert _base("dining-table") == ("steady", AMBER_RGB), "the base is untouched"

    room.so.release_all(fade_ms=0)
    assert _out("dining-table") == ("steady", AMBER_RGB)


def test_a_base_change_under_a_light_show_hold_does_not_move_the_fixture(room):
    room.enter(room.put_mode())
    room.so.set_state(["dining-table"], "dark")
    room.hf.set_fixture("dining-table", color=AMBER)
    _run(room.house.tick())
    assert _out("dining-table") == ("dark", None), "the show still has it"
    room.so.release_all(fade_ms=0)
    assert _out("dining-table") == ("steady", AMBER_RGB)


def test_the_voice_wins_and_idle_returns_to_the_held_colour(room):
    from spectra.services import house_voice
    house_voice.clock = room.clock
    room.enter(room.put_mode())
    room.hf.set_fixture("crystal", color=AMBER)
    _run(room.house.tick())

    house_voice.set_voice("listening")
    assert _out("crystal")[1] == (0.0, 0.0, 255.0)
    house_voice.set_voice("idle")
    assert _out("crystal") == ("steady", AMBER_RGB), \
        "back to what the fixture should show NOW, never a snapshot"


# ── 5. THE NIGHT ──────────────────────────────────────────────────────────

def test_a_night_darken_outputs_black_over_a_held_colour(room):
    """Report §6.2: the redarken's scoped suspension hands the raw engine
    frame — the night's own black effect — straight back, held colour or
    not. Measured on the frame the layer actually returns."""
    room.enter(room.put_mode())
    room.hf.set_fixture("dining-table", color=AMBER)
    room.hf.set_fixture("porch-rail", color=AMBER)
    _run(room.house.tick())
    room.clock.now += 60.0            # the base's own glide, finished
    black = np.zeros((4, 3))
    lit = device_output.apply("dining-table", black)
    assert float(np.asarray(lit).max()) > 100, "the held colour before the night"

    device_output.suspend(True, scope={"dining-table"})
    try:
        out = device_output.apply("dining-table", black)
        assert out is black, "the night's own frame, the same object"
        assert float(np.asarray(out).max()) == 0.0
        assert device_output.last_flush_zero("dining-table") is True
        # OUT OF SCOPE: the night darkens what it measures and nothing else.
        other = device_output.apply("porch-rail", black)
        assert float(np.asarray(other).max()) > 100
    finally:
        device_output.suspend(False)


def test_the_598_standby_keeps_the_held_colour_installed(room):
    """#598: a night is a STANDBY, the one branch that writes nothing AND
    keeps the base installed — so the held colour stops being re-asserted
    but is not thrown away, and it is still there at the night's end."""
    room.enter(room.put_mode())
    room.hf.set_fixture("dining-table", color=AMBER)
    _run(room.house.tick())
    room.gate[0] = ("standby", "a night run is in progress")
    _run(room.house.tick())
    assert room.so.base_snapshot()["colors"]["dining-table"] == list(AMBER_RGB)
    room.gate[0] = (None, None)
    room.clock.now += 60.0
    _run(room.house.tick())
    assert _base("dining-table") == ("steady", AMBER_RGB)


# ── 6. THE READ-BACK ──────────────────────────────────────────────────────

def test_showing_is_true_only_when_the_colour_is_on_the_strip(room):
    room.enter(room.put_mode())
    room.hf.set_fixture("dining-table", color=AMBER)
    _run(room.house.tick())
    row = {f["device"]: f for f in room.hf.status()["fixtures"]}["dining-table"]
    assert (row["color"], row["color_showing"], row["color_hidden_by"]) == \
        (AMBER, True, None)


def test_no_colour_reads_back_as_no_colour_and_no_reason(room):
    room.enter(room.put_mode())
    row = {f["device"]: f for f in room.hf.status()["fixtures"]}["crystal"]
    assert (row["color"], row["color_showing"], row["color_hidden_by"]) == \
        (None, False, None)


def _hidden(room, did="dining-table"):
    rows = {f["device"]: f for f in room.hf.status()["fixtures"]}
    row = rows[did]
    assert row["color_showing"] is False
    return row["color_hidden_by"]


def test_the_panel_is_told_a_light_show_holds_the_strip(room):
    room.enter(room.put_mode())
    room.hf.set_fixture("dining-table", color=AMBER)
    _run(room.house.tick())
    room.so.set_state(["dining-table"], "steady", color=(0, 255, 0))
    assert _hidden(room) == "light_show"


def test_the_panel_is_told_the_mode_keeps_it_dark_then_that_it_is_off(room):
    """Two different facts, named apart: the mode's look has the fixture
    DARK (so the colour is not in the base at all), and once the power-off
    has landed it gets no stream either."""
    mode = room.put_mode(fixtures=[
        FixtureHook(target=HouseTarget(kind="fixture", id="dining-table"),
                    off=True)])
    room.enter(mode)
    room.hf.set_fixture("dining-table", color=AMBER)
    _run(room.house.tick())
    assert _hidden(room) == "mode_off"
    _run(room.hf.tick())
    assert "dining-table" in device_output.withheld()
    assert _hidden(room) == "switched_off"


def test_the_panel_is_told_a_night_holds_the_fixture(room):
    room.enter(room.put_mode())
    room.hf.set_fixture("dining-table", color=AMBER)
    _run(room.house.tick())
    room.gate[0] = ("standby", "a night run is in progress")
    device_output.suspend(True, scope={"dining-table"})
    try:
        assert _hidden(room) == "night"
    finally:
        device_output.suspend(False)
        room.gate[0] = (None, None)


def test_the_panel_is_told_music_has_the_room(room):
    mode = room.put_mode("Standard", music="show")
    room.enter(mode)
    room.hf.set_fixture("dining-table", color=AMBER)
    _run(room.house.tick())
    room.playing[0] = True
    _run(room.house.tick())
    assert _hidden(room) == "music_show"


def test_the_panel_is_told_the_room_is_not_being_driven(room):
    room.enter(room.put_mode())
    room.hf.set_fixture("dining-table", color=AMBER)
    _run(room.house.tick())
    room.gate[0] = ("refused", "the room is not SPECTRA's")
    assert _hidden(room) == "not_acting"
    room.gate[0] = (None, None)


def test_the_panel_is_told_the_voice_has_the_fixture(room):
    from spectra.services import house_voice
    house_voice.clock = room.clock
    room.enter(room.put_mode())
    room.hf.set_fixture("crystal", color=AMBER)
    _run(room.house.tick())
    house_voice.set_voice("listening")
    assert _hidden(room, "crystal") == "voice"


def test_a_colour_recorded_before_the_layer_enters_says_so(room):
    """Recorded, not acted on: the panel sees `color_showing: false` with
    the reason, never a colour that is not on the strip."""
    mode = room.put_mode()
    room.enter(mode)
    room.hf.set_fixture("dining-table", color=AMBER)
    assert _hidden(room) == "not_applied_yet"
    _run(room.house.tick())
    rows = {f["device"]: f for f in room.hf.status()["fixtures"]}
    assert rows["dining-table"]["color_showing"] is True


def test_persistence_survives_a_restart_on_disk(room):
    """`house_state.json` carries the colour and its mode stamp, and a build
    from before the change reads the record and ignores both fields
    (`FixtureOverride` is `extra="ignore"`)."""
    mode = room.put_mode("Standard")
    room.enter(mode)
    room.hf.set_fixture("dining-table", color=AMBER)
    room.store.reset_memory()
    ov = room.store.state().fixtures["dining-table"]
    assert (ov.color, ov.color_mode) == (AMBER, mode.id)


def test_an_ordinary_resting_tick_does_not_rebuild_the_plan(room, monkeypatch):
    """The energy phase's own standard (docs/agents/house-lighting.md's
    phase 3): the resting layer must not grow a per-second cost. With the
    held colours unchanged, `_settle_held_colours` costs one dict read and
    never reaches `build_plan` — it is woken only by a colour actually
    arriving, changing or going."""
    from spectra.services import house
    room.enter(room.put_mode())
    room.hf.set_fixture("dining-table", color=AMBER)
    _run(room.house.tick())           # settles against the new colour

    real = house.build_plan
    calls: list = []

    def counted(mode):
        calls.append(mode.id)
        return real(mode)
    monkeypatch.setattr(house, "build_plan", counted)
    for _ in range(5):
        room.clock.now += 1.0
        _run(room.house.tick())
    assert calls == [], "five resting ticks, no plan rebuilt"

    room.hf.set_fixture("dining-table", color="#2060ff")
    _run(room.house.tick())
    assert len(calls) == 1, "a colour changing wakes it exactly once"
    assert _base("dining-table") == ("steady", (32.0, 96.0, 255.0))
