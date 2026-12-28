"""HOUSE LIGHTING phase 2 — the fixtures half of the Home Assistant seam
(spectra/services/house_fixtures.py). The proofs, in the module's order:

  1. INERT: no mode, the room released, or standby → nothing withheld and
     no WLED written; a request is still RECORDED.
  2. POWER ONLY, BRIGHTNESS IS HOME ASSISTANT'S (2026-10-12): a mode
     driving the room switches every in-scope WLED on with {"on": true}
     ALONE (confirmed by read-back); no payload anywhere carries "bri"; Hue
     and dummies are never written; nothing is read or written on the
     clock — Home Assistant raising a brightness or switching a fixture off
     stands until the next mode change; a restart under the same mode
     writes nothing.
  3. LEND: TV Music off / a media source on → the TV strip is withheld and
     told {"live": false}; the sconces on the same virtual are untouched;
     return → power-on write FIRST, stream after.
  4. ON / OFF: off = withheld, then {"live": false}, then {"on": false};
     on = {"on": true} while still withheld, stream after.
  5. SCOPE (PR 317): a fixture outside the take is recorded, never written.
  6. HAND-BACK: a fixture this process switched off is switched back on
     when the mode is cleared while SPECTRA still holds the room.
  7. RECHECK: re-find, re-init, re-apply power (never brightness) when it
     answers;
     unknown / outside-the-take named; not acted on when the room is not
     SPECTRA's.
  11. DUPLICATE HARDWARE (sconce-flicker-tv-mode, 2026-10-07): a device-
     config row sharing its hardware_id with another in-scope row that
     backs a virtual is never written to at all — not held on, not
     switched off — regardless of whether a mode also names it.

No network: the WLED transport, the host, relocation and the probe are
fakes behind house_fixtures.deps.
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from spectra.models.house_mode import FixtureHook, HouseMode, HouseTarget


class FakeDev:
    def __init__(self, did, name, kind="wled", hardware_id=None):
        self.id = did
        self.name = name
        self.type = kind
        self.wled = SimpleNamespace(ip_address=f"ip-{did}") if kind == "wled" else None
        self._destination = "10.0.0.1" if kind == "wled" else None
        self.frozen = False
        self.hardware_id = hardware_id


class FakeVirtual:
    """Just enough of a real Virtual for _virtual_ids_by_device's reverse
    lookup: `_segments` is a list of (device_id, ...) tuples."""
    def __init__(self, segments):
        self._segments = segments


class FakeHost:
    def __init__(self, scope=None):
        self.devices = {
            "crystal": FakeDev("crystal", "Crystal"),
            "tv-backlight": FakeDev("tv-backlight", "TV Mapper"),
            "sconce-kitchen-left": FakeDev("sconce-kitchen-left", "Sconce, Kitchen, Left"),
            "sconce-kitchen-right": FakeDev("sconce-kitchen-right", "Sconce, Kitchen, Right"),
            "porch-rail": FakeDev("porch-rail", "Porch Rail"),
            "hue-lights": FakeDev("hue-lights", "Hue Lights", kind="hue"),
            "radial-dummy": FakeDev("radial-dummy", "Radial Dummy", kind="dummy"),
            "gap-matrix": FakeDev("gap-matrix", "gap", kind="dummy"),
        }
        self.virtuals = {}
        self._scope = scope

    def scope_device_ids(self):
        return self._scope


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class World:
    pass


@pytest.fixture
def seam(monkeypatch):
    from spectra.services import house, house_fixtures, house_store, show_output
    w = World()
    w.host = FakeHost()
    w.clock = Clock()
    w.gate = [(None, None)]
    w.refusal = [None]
    w.posts: list = []
    w.state = {d: {"on": True, "bri": 34, "live": True} for d in w.host.devices}
    w.reads: list = []
    w.gates: dict = {}            # did -> asyncio.Event blocking its posts
    w.unreadable: set = set()

    monkeypatch.setattr(house, "gate", lambda: w.gate[0])

    async def no_house_tick():
        return None
    # The resting layer itself is test_house_lighting.py's business; here
    # set_media must only move the facts the seam reads.
    monkeypatch.setattr(house, "tick", no_house_tick)
    # A test stamps `off_ready` with this clock and the house compares it with
    # its own. Its real one is time since boot, which on a machine booted less
    # than 1000 s ago is still short of the stamp.
    monkeypatch.setattr(house.deps, "clock", w.clock)
    monkeypatch.setattr(show_output, "ownership_refusal", lambda: w.refusal[0])
    monkeypatch.setattr(show_output, "_host", lambda: w.host)

    async def post(dev, payload):
        ev = w.gates.get(dev.id)
        if ev is not None:
            await ev.wait()
        w.posts.append((dev.id, dict(payload)))
        st = w.state[dev.id]
        for k in ("on", "bri", "live"):
            if k in payload:
                st[k] = payload[k]

    async def get_state(dev):
        w.reads.append(dev.id)
        if dev.id in w.unreadable:
            raise TimeoutError("no answer")
        return dict(w.state[dev.id])

    async def no_sleep(_s):
        await asyncio.sleep(0)

    w.reach = {"ok": True, "after": 0, "calls": 0}

    async def reachable(did):
        w.reach["calls"] += 1
        if w.reach["calls"] > w.reach["after"]:
            return True, ""
        return False, "no answer"

    w.relocated: list = []
    w.reinited: list = []

    async def relocate(dev, host):
        w.relocated.append(dev.id)
        return False

    async def reinit(dev):
        w.reinited.append(dev.id)
        return True

    async def report_refresh():
        return None

    w.released = [False]
    w.ip_posts: list = []

    async def post_ip(ip, payload):
        did = ip[len("ip-"):]
        w.ip_posts.append((did, dict(payload)))
        if did in w.unreachable_ips:
            raise TimeoutError("no answer")
        w.state[did].update({k: payload[k] for k in ("on",) if k in payload})

    async def get_ip(ip):
        did = ip[len("ip-"):]
        if did in w.unreachable_ips:
            raise TimeoutError("no answer")
        return dict(w.state[did])
    w.unreachable_ips: set = set()

    house_fixtures.deps = house_fixtures.Deps(
        post=post, get_state=get_state, host=lambda: w.host,
        relocate=relocate, reinit=reinit, reachable=reachable,
        report_refresh=report_refresh, clock=w.clock, sleep=no_sleep,
        post_ip=post_ip, get_ip=get_ip, released=lambda: w.released[0])
    w.hf, w.house, w.store = house_fixtures, house, house_store

    def set_mode(name="Standard", fixtures=None):
        mode = house_store.put_mode(HouseMode(name=name, fixtures=fixtures or []))
        st = house_store.state()
        st.mode_id = mode.id
        house_store.save_state()
        return mode
    w.set_mode = set_mode
    return w


async def _settle(hf, passes=2):
    """A supervisor pass, then every write it started, then a pass to push
    what they changed."""
    for _ in range(passes):
        await hf.tick()
        while hf._rt.inflight:
            tasks = [t for _, t in list(hf._rt.inflight.values())]
            await asyncio.gather(*tasks, return_exceptions=True)
    await hf.tick()


def _run(coro):
    return asyncio.run(coro)


WLEDS = {"crystal", "tv-backlight", "sconce-kitchen-left",
         "sconce-kitchen-right", "porch-rail"}
#: the WLEDs whose power a mode switches — never the TV strip, whose power
#: and master brightness are Home Assistant's (2026-11-12)
SWITCHED = WLEDS - {"tv-backlight"}


# ═══ 1. inert ═══════════════════════════════════════════════════════════════

def test_with_no_mode_nothing_but_the_tv_lend_is_withheld_or_written(seam):
    """No mode drives the room: a fixture's own off request is recorded but
    never acted on — except the TV strip's lend, which must still apply
    (fm/tv-lend-no-mode) so Hyperion's frames to tv-backlight are never
    dropped by Spectra's own stream."""
    from fx import device_output
    seam.hf.set_tv_music(False)
    seam.hf.set_fixture("crystal", power="off")
    _run(_settle(seam.hf))
    assert seam.posts == [("tv-backlight", {"live": False})]
    assert device_output.withheld() == {
        "tv-backlight": "lent: TV Music is off — Hyperion drives the strip"}
    # …and the crystal's own off request is recorded but not acted on
    st = seam.store.state()
    assert st.tv_music is False and st.fixtures["crystal"].power == "off"


def test_with_no_mode_the_tv_strip_is_not_lent_while_tv_music_is_on(seam):
    """Same no-mode room, but TV Music is on (its default): no lend reason
    exists, so the strip is left alone exactly as before this fix."""
    from fx import device_output
    _run(_settle(seam.hf))
    assert seam.posts == []
    assert device_output.withheld() == {}


def test_a_released_room_is_never_written(seam):
    from fx import device_output
    seam.set_mode()
    seam.refusal[0] = "the room is released"
    seam.hf.set_fixture("crystal", power="off")
    _run(_settle(seam.hf))
    assert seam.posts == []
    assert device_output.withheld() == {}


def test_standby_changes_nothing(seam):
    from fx import device_output
    seam.set_mode()
    _run(_settle(seam.hf))
    seam.posts.clear()
    seam.gate[0] = ("standby", "a camera run is measuring the room")
    seam.hf.set_tv_music(False)
    _run(_settle(seam.hf))
    assert seam.posts == []
    assert "tv-backlight" not in device_output.withheld()


# ═══ 2. power only — brightness is Home Assistant's ════════════════════════

def _no_bri(seam):
    sent = [p for _d, p in seam.posts] + [p for _d, p in seam.ip_posts]
    assert all("bri" not in p for p in sent), \
        f"a WLED's brightness is Home Assistant's — Spectra sent {sent}"


def test_a_mode_switches_every_in_scope_wled_on_and_never_sends_bri(seam):
    seam.set_mode()
    _run(_settle(seam.hf))
    written = {did for did, p in seam.posts}
    assert written == SWITCHED, \
        "Hue / dummies / the TV strip must never be power-switched"
    for did, payload in seam.posts:
        assert payload == {"on": True}
    for did in WLEDS:
        assert seam.state[did]["bri"] == 34       # his brightness, untouched
    for did in SWITCHED:
        assert seam.hf._rt.applied[did].outcome == "landed"
    status = seam.hf.status()
    assert status["brightness_owner"] == "home_assistant"
    assert "own_brightness" not in status and "corrections" not in status


def test_three_fixtures_left_at_bri_1_are_never_raised(seam):
    """The morning of 2026-10-12: the TV strip and both sconces sat at bri 1
    (the retired soft power-on). Spectra never raises them — HA does."""
    for did in ("tv-backlight", "sconce-kitchen-left", "sconce-kitchen-right"):
        seam.state[did]["bri"] = 1
    seam.set_mode()
    _run(_settle(seam.hf))
    seam.clock.now += 3600
    _run(_settle(seam.hf))
    for did in ("tv-backlight", "sconce-kitchen-left", "sconce-kitchen-right"):
        assert seam.state[did]["bri"] == 1
    _no_bri(seam)


def test_home_assistant_raising_a_brightness_stands(seam):
    seam.set_mode()
    _run(_settle(seam.hf))
    seam.posts.clear()
    seam.reads.clear()
    seam.state["crystal"]["bri"] = 255                 # HA raised it
    seam.clock.now += 3600
    _run(_settle(seam.hf))
    assert seam.posts == [] and seam.reads == [], \
        "nothing is read or written on the clock"
    assert seam.state["crystal"]["bri"] == 255


def test_home_assistant_switching_off_stands_until_the_next_mode_change(seam):
    """D2a: power is switched only when the house mode changes — never
    re-asserted, so an HA "off" stands until the next mode change."""
    seam.set_mode()
    _run(_settle(seam.hf))
    seam.posts.clear()
    seam.state["crystal"]["on"] = False                # HA switched it off
    seam.clock.now += 3600
    _run(_settle(seam.hf))
    assert seam.posts == []
    assert seam.state["crystal"]["on"] is False
    seam.set_mode(name="Evening")                      # the next mode change
    _run(_settle(seam.hf))
    assert ("crystal", {"on": True}) in seam.posts
    assert seam.state["crystal"]["on"] is True
    _no_bri(seam)


def test_a_restart_under_the_same_mode_writes_nothing(seam):
    """The record of what Spectra last switched is durable, so a process
    restart (fresh runtime, state reloaded from disk) under the SAME mode
    writes nothing at all — a restart is not a mode change."""
    seam.set_mode()
    _run(_settle(seam.hf))
    seam.posts.clear()
    seam.state["crystal"]["on"] = False                # HA's off, mid-take
    seam.hf._rt = seam.hf._Runtime()                   # a restart
    seam.store.reset_memory()
    _run(_settle(seam.hf))
    assert seam.posts == []
    assert seam.state["crystal"]["on"] is False
    assert seam.hf._rt.applied["crystal"].outcome == "kept"


def test_a_media_overlay_is_a_mode_change(seam):
    """The effective mode (TV while a source plays) is what power follows."""
    seam.set_mode()
    seam.store.put_mode(HouseMode(name="TV", ha_aliases=["TV"]))
    _run(_settle(seam.hf))
    seam.posts.clear()
    seam.state["crystal"]["on"] = False

    async def scenario():
        await seam.house.set_media(source="roku", state="playing")
        await _settle(seam.hf)
    _run(scenario())
    assert ("crystal", {"on": True}) in seam.posts
    _no_bri(seam)


def test_a_pre_take_entry_stored_with_a_brightness_loads_without_it():
    from spectra.models.house_mode import HouseState
    st = HouseState(pre_take={"crystal": {"on": True, "bri": 34, "ip": "x",
                                          "at_ms": 1}})
    assert st.pre_take == {"crystal": {"on": True, "ip": "x", "at_ms": 1}}


def test_the_retired_brightness_settings_load_away():
    from spectra.models.house_mode import HouseSettings
    s = HouseSettings(**{"own_brightness": True, "owned_brightness": 120})
    dumped = s.model_dump()
    assert "own_brightness" not in dumped and "owned_brightness" not in dumped


def test_a_scene_fire_never_writes_a_wleds_master_brightness(tmp_path, monkeypatch):
    """A scene fire writes EFFECT config (software pixel scaling) through
    fx_seam — never a WLED's hardware `bri`. Proven against the real render
    pipeline: a scene-fire-shaped write (fx_seam.apply_writes, carrying a
    brightness change) is driven through a real FxHost onto a device
    carrying a real fx.utils.WLED handle, with `WLED._wled_request` — the
    ONE choke point every WLED HTTP call passes through — recording every
    call it would make. None land: nothing in Spectra writes a WLED's
    hardware `bri` at all (2026-10-12)."""
    import asyncio
    from types import SimpleNamespace as _NS

    from fx import facade, headless, light_ownership
    from fx.utils import WLED
    from spectra.services import fx_seam

    calls: list[tuple] = []

    async def _recording_request(method, ip_address, endpoint, timeout=0.5,
                                  **kwargs):
        calls.append((getattr(method, "__name__", str(method)), endpoint))
        return _NS(ok=True, json=lambda: {})

    monkeypatch.setattr(WLED, "_wled_request", staticmethod(_recording_request))
    monkeypatch.setattr(light_ownership, "load",
                        lambda: _NS(owner=light_ownership.SPECTRA))

    async def go():
        config_dir = str(tmp_path / "scene-fire-fx")
        host = await headless.start_headless_host(
            config_dir, pixel_count=16, rows=1, device_id="crystal",
            initial_effect={"type": "singleColor",
                            "config": {"color": "#000000", "brightness": 0.0}})
        device = host.devices.get("crystal")
        device._type = "wled"
        device.wled = WLED("10.0.0.50")
        facade.set_host(host)
        try:
            await fx_seam.apply_writes(
                [{"virtual_id": "crystal", "effect_type": "singleColor",
                  "config": {"color": "#ffffff", "brightness": 1.0}}])
        finally:
            facade.set_host(None)
            await host.shutdown()

    asyncio.run(go())
    assert calls == []


# ═══ 3. lend ════════════════════════════════════════════════════════════════

def test_tv_music_off_lends_the_strip_and_leaves_the_sconces(seam):
    from fx import device_output
    seam.set_mode()
    _run(_settle(seam.hf))
    seam.posts.clear()
    seam.hf.set_tv_music(False)
    _run(_settle(seam.hf))
    assert set(device_output.withheld()) == {"tv-backlight"}
    assert seam.posts == [("tv-backlight", {"live": False})]
    assert seam.hf.tv_strip_status()["owner"] == "hyperion"


def test_reclaim_writes_nothing_and_just_streams_again(seam):
    """TV Music back on: the strip is simply streamed again — no power
    write, its power is Home Assistant's (2026-11-12)."""
    from fx import device_output

    async def scenario():
        seam.set_mode()
        await _settle(seam.hf)
        seam.hf.set_tv_music(False)
        await _settle(seam.hf)
        assert "tv-backlight" in device_output.withheld()
        seam.posts.clear()
        seam.hf.set_tv_music(True)
        await _settle(seam.hf)
        assert "tv-backlight" not in device_output.withheld()
        assert seam.posts == []
    _run(scenario())
    assert seam.hf.tv_strip_status()["owner"] == "spectra"


def test_a_media_source_lends_the_strip_until_it_stops(seam):
    from fx import device_output

    async def scenario():
        seam.set_mode()
        await _settle(seam.hf)
        await seam.house.set_media(source="roku", state="playing")
        await _settle(seam.hf)
        assert "tv-backlight" in device_output.withheld()
        assert "Roku" in seam.hf.tv_strip_status()["why"] \
            or "roku" in seam.hf.tv_strip_status()["why"]
        await seam.house.set_media(source="roku", state="stopped")
        await _settle(seam.hf)
        assert "tv-backlight" not in device_output.withheld()
    _run(scenario())


def test_an_explicit_lend_is_honoured_and_given_back(seam):
    from fx import device_output
    seam.set_mode()
    res = seam.hf.set_fixture("tv-backlight", lent_to="hyperion")
    assert res["status"] == "recorded"
    _run(_settle(seam.hf))
    assert "tv-backlight" in device_output.withheld()
    seam.hf.set_fixture("tv-backlight", lent_to=None)
    _run(_settle(seam.hf))
    assert "tv-backlight" not in device_output.withheld()


# ═══ 3b. the TV power fact (fm/tv-off-spectra-owns) ════════════════════════

def test_tv_off_and_tv_music_off_does_not_lend_the_strip(seam):
    """The reported overnight failure: TV off, TV Music manually off too —
    Spectra must keep the strip (never hand it to Hyperion/HyperHDR) since
    the TV itself has no signal for the grabber to paint."""
    from fx import device_output
    seam.set_mode()
    _run(_settle(seam.hf))
    seam.posts.clear()
    seam.hf.set_tv_power("off")
    seam.hf.set_tv_music(False)
    _run(_settle(seam.hf))
    assert "tv-backlight" not in device_output.withheld()
    assert seam.hf.tv_strip_status()["owner"] == "spectra"


def test_tv_off_and_media_active_does_not_lend_the_strip(seam):
    from fx import device_output
    seam.set_mode()
    _run(_settle(seam.hf))
    seam.hf.set_tv_power("off")
    _run(seam.house.set_media(source="roku", state="playing"))
    _run(_settle(seam.hf))
    assert "tv-backlight" not in device_output.withheld()
    assert seam.hf.tv_strip_status()["owner"] == "spectra"


def test_tv_on_and_tv_music_off_still_lends_the_strip(seam):
    """TV reads on: today's tv_music/media rules apply exactly as before
    this change."""
    from fx import device_output
    seam.set_mode()
    _run(_settle(seam.hf))
    seam.posts.clear()
    seam.hf.set_tv_power("on")
    seam.hf.set_tv_music(False)
    _run(_settle(seam.hf))
    assert "tv-backlight" in device_output.withheld()
    assert seam.hf.tv_strip_status()["owner"] == "hyperion"


def test_tv_power_never_reported_keeps_todays_behaviour(seam):
    """No HA post yet (tv_power stays None): tv_music/media lend exactly as
    they did before this change existed."""
    from fx import device_output
    seam.set_mode()
    _run(_settle(seam.hf))
    assert seam.store.state().tv_power is None
    seam.hf.set_tv_music(False)
    _run(_settle(seam.hf))
    assert "tv-backlight" in device_output.withheld()
    assert seam.hf.tv_strip_status()["owner"] == "hyperion"


def test_tv_power_survives_a_restart(seam):
    """The fact is written to durable state, like tv_music, so a restart
    (a fresh `state()` read) keeps it."""
    seam.hf.set_tv_power("off")
    st = seam.store.state()
    assert st.tv_power is False
    assert st.tv_power_raw == "off"


def test_tv_power_normalizes_playing_paused_idle_as_on(seam):
    for raw in ("on", "playing", "paused", "idle"):
        res = seam.hf.set_tv_power(raw)
        assert res["tv_power"] is True, raw


def test_tv_power_normalizes_unavailable_and_standby_as_off(seam):
    for raw in ("off", "unavailable", "standby"):
        res = seam.hf.set_tv_power(raw)
        assert res["tv_power"] is False, raw


def test_tv_power_unrecognized_state_changes_nothing(seam):
    seam.hf.set_tv_power("on")
    res = seam.hf.set_tv_power("some_future_webos_state")
    assert res["status"] == "unrecognized"
    assert res["tv_power"] is True
    assert seam.store.state().tv_power is True


def test_tv_power_explicit_lend_override_still_applies_when_tv_off(seam):
    """An explicit `lent_to` isn't the tv_music/media grounds this change
    gates — it still lends the strip even with the TV reading off."""
    from fx import device_output
    seam.set_mode()
    seam.hf.set_tv_power("off")
    seam.hf.set_fixture("tv-backlight", lent_to="hyperion")
    _run(_settle(seam.hf))
    assert "tv-backlight" in device_output.withheld()


def _no_tv_power(seam):
    """No payload to the TV strip ever carries power or brightness — over
    the device transport or the hand-back's own by-address one."""
    for did, payload in seam.posts + seam.ip_posts:
        if did == "tv-backlight":
            assert "on" not in payload and "bri" not in payload, \
                f"Spectra wrote {payload} to the TV strip — its power and " \
                f"master brightness are Home Assistant's"


def _tv_mode_off(seam, name="TV"):
    seam.set_mode(name, fixtures=[
        FixtureHook(target=HouseTarget(kind="fixture", id="tv-backlight"),
                    off=True)])
    # house.py's own supervisor (a no-op in this harness) has landed the
    # mode's fade-to-black: the strip is in mode_off_devices().
    seam.house._rt.off_ready["tv-backlight"] = seam.clock.now
    seam.house._rt.phase = seam.house.PHASE_RESTING


def test_a_mode_off_tv_strip_stays_lent_while_hyperion_is_not_yet_streaming(seam):
    """THE 2026-11-12 INCIDENT: mode 'TV' lists tv-backlight off, TV Music
    is off (lent), and HyperHDR has not started streaming yet. The strip
    must stay LENT — one {"live": false}, nothing else — never switched
    off (the old Hyperion-gated rule posted {"on": false} under the Roku)."""
    from fx import device_output
    _tv_mode_off(seam)
    seam.hf.set_tv_music(False)
    assert seam.hf.desired()["tv-backlight"][0] == seam.hf.TARGET_LENT
    _run(_settle(seam.hf))
    assert device_output.withheld().get("tv-backlight") == \
        "lent: TV Music is off — Hyperion drives the strip"
    assert [p for d, p in seam.posts if d == "tv-backlight"] == [{"live": False}]
    assert seam.state["tv-backlight"]["on"] is True
    # …and it stays that way on later passes (the incident's 21:41:54 repeat)
    seam.clock.now += 120
    _run(_settle(seam.hf))
    assert [p for d, p in seam.posts if d == "tv-backlight"] == [{"live": False}]
    _no_tv_power(seam)


def test_media_paused_then_playing_keeps_the_strip_lent_live_false_only(seam):
    """THE SECOND 2026-11-12 REPRO: mode 'TV' lists tv-backlight off, TV
    Music off, Roku paused (22:04:17) -> lent; Roku playing (22:04:57) ->
    lent, then the old rule switched it off at 22:05:07 under the Roku.
    Through paused -> playing, and passes after the fade has landed, the
    strip only ever gets {"live": false} — never `on`, never `bri`."""
    from fx import device_output

    async def scenario():
        _tv_mode_off(seam)
        seam.hf.set_tv_music(False)
        await seam.house.set_media(source="roku", state="paused")
        await _settle(seam.hf)
        assert seam.hf.desired()["tv-backlight"][0] == seam.hf.TARGET_LENT
        seam.clock.now += 40
        await seam.house.set_media(source="roku", state="playing")
        await _settle(seam.hf)
        assert seam.hf.desired()["tv-backlight"][0] == seam.hf.TARGET_LENT
        # the mode's fade lands again after the overlay change
        seam.house._rt.off_ready["tv-backlight"] = seam.clock.now
        seam.clock.now += 10
        await _settle(seam.hf)
        assert seam.hf.desired()["tv-backlight"][0] == seam.hf.TARGET_LENT
    _run(scenario())
    assert "tv-backlight" in device_output.withheld()
    tv = [p for d, p in seam.posts if d == "tv-backlight"]
    assert tv and all(p == {"live": False} for p in tv)
    assert seam.state["tv-backlight"]["on"] is True
    _no_tv_power(seam)


def test_a_borrowed_tv_strip_is_skipped_then_relent_on_release(seam, monkeypatch):
    """The cross-module borrow handshake (fm/spectra-voice-indicators):
    while house_voice is borrowing the lent TV strip, desired() skips it
    entirely, so tick()'s "no longer acted on" cleanup forgets its
    power_applied record via _forget_power. The moment the borrow ends,
    _power_due sees a fresh take and the one {"live": false} hand-back is
    reissued through _transition — the existing lend path, not a second
    one invented for the borrow."""
    from fx import device_output
    from spectra.services import house_voice
    seam.set_mode()
    seam.hf.set_tv_music(False)
    _run(_settle(seam.hf))
    assert [p for d, p in seam.posts if d == "tv-backlight"] == [{"live": False}]
    assert "tv-backlight" in seam.store.state().power_applied
    seam.posts.clear()

    monkeypatch.setattr(house_voice, "borrowed_device", lambda: "tv-backlight")
    _run(seam.hf.tick())
    assert "tv-backlight" not in seam.hf.desired()
    assert "tv-backlight" not in seam.store.state().power_applied, (
        "the borrow's own un-withhold tick must forget the lend's power "
        "record, or the hand-back write below would be silently suppressed")
    assert "tv-backlight" not in device_output.withheld()
    assert seam.posts == []

    monkeypatch.setattr(house_voice, "borrowed_device", lambda: None)
    _run(_settle(seam.hf))
    assert seam.hf.desired()["tv-backlight"][0] == seam.hf.TARGET_LENT
    assert [p for d, p in seam.posts if d == "tv-backlight"] == [{"live": False}], (
        "the borrow ending must re-issue the ordinary lend hand-back")
    assert device_output.withheld().get("tv-backlight") == \
        "lent: TV Music is off — Hyperion drives the strip"


def test_a_mode_off_tv_strip_that_is_not_lent_is_streamed_never_switched(seam):
    """No lend: a mode's off list does not switch the TV strip off — it is
    streamed (the fade's black) and nothing is written to it."""
    from fx import device_output
    _tv_mode_off(seam)
    _run(_settle(seam.hf))
    assert "tv-backlight" not in seam.hf.desired()
    assert "tv-backlight" not in device_output.withheld()
    assert [p for d, p in seam.posts if d == "tv-backlight"] == []


def test_a_tv_strip_off_override_is_never_written(seam):
    seam.set_mode()
    seam.hf.set_fixture("tv-backlight", power="off")
    _run(_settle(seam.hf))
    assert [p for d, p in seam.posts if d == "tv-backlight"] == []
    _no_tv_power(seam)


def test_the_tv_strip_is_streamed_but_never_powered_on_by_a_mode(seam):
    """TV Music on (the Admiral's default, no mode off): the strip is
    streamed — and Spectra does not power it on; Home Assistant does."""
    from fx import device_output
    seam.state["tv-backlight"]["on"] = False
    seam.set_mode()
    _run(_settle(seam.hf))
    assert "tv-backlight" not in device_output.withheld()
    assert [p for d, p in seam.posts if d == "tv-backlight"] == []
    assert seam.state["tv-backlight"]["on"] is False


def test_no_path_ever_writes_power_to_the_tv_strip(seam):
    """Drive the strip through every state the seam knows — modes on/off,
    lend on/off, a media overlay, an override, clearing the mode, a
    release with a stale pre-take entry — and prove no payload to it ever
    carries `on` or `bri`."""
    async def scenario():
        _tv_mode_off(seam)
        await _settle(seam.hf)
        seam.hf.set_tv_music(False)
        await _settle(seam.hf)
        await seam.house.set_media(source="roku", state="playing")
        await _settle(seam.hf)
        seam.hf.set_tv_music(True)
        await seam.house.set_media(source="roku", state="stopped")
        await _settle(seam.hf)
        seam.hf.set_fixture("tv-backlight", power="off")
        await _settle(seam.hf)
        seam.hf.set_fixture("tv-backlight", power="on")
        await _settle(seam.hf)
        seam.hf.set_fixture("tv-backlight", power=None)
        seam.set_mode("Standard")
        await _settle(seam.hf)
        # clearing the mode while a stale "we switched it off" record exists
        st = seam.store.state()
        st.power_applied["tv-backlight"] = {"mode": "x", "target": "off",
                                            "on": False}
        st.mode_id = None
        seam.store.save_state()
        await _settle(seam.hf)
        # a release with a stale pre-take entry from an older build
        st.pre_take["tv-backlight"] = {"on": True, "ip": "ip-tv-backlight",
                                       "at_ms": 0}
        st.power_applied["tv-backlight"] = {"mode": "x", "target": "off",
                                            "on": False}
        seam.store.save_state()
        seam.refusal[0] = "the room is released"
        seam.released[0] = True
        await seam.hf.tick()
        if seam.hf._rt.handback_task is not None:
            await seam.hf._rt.handback_task
    _run(scenario())
    _no_tv_power(seam)
    assert "tv-backlight" not in seam.store.state().pre_take
    assert any(p == {"live": False} for d, p in seam.posts if d == "tv-backlight")


def test_transition_refuses_a_power_write_to_a_tv_strip(seam):
    """The last line of defence: even asked directly, _transition never
    writes {"on": ...} to a TV strip."""
    dev = seam.host.devices["tv-backlight"]
    for target in (seam.hf.TARGET_ON, seam.hf.TARGET_OFF):
        _run(seam.hf._transition("tv-backlight", dev, target, "test",
                                 owned=True))
    assert seam.posts == [] and seam.reads == []


def test_a_generically_lent_non_tv_strip_stays_lent_even_when_a_mode_powers_it_off(seam):
    """The Hyperion override (2026-10-05) is scoped to TV strips only — a
    fixture lent via the generic FixtureOverride.lent_to API (not a TV
    strip, never confirmed streaming by Hyperion) must stay lent even
    while a mode's own plan also wants it powered off."""
    from fx import device_output
    seam.set_mode("Away", fixtures=[
        FixtureHook(target=HouseTarget(kind="fixture", id="crystal"), off=True)])
    seam.hf.set_fixture("crystal", lent_to="someone else")
    # house.py's own supervisor has landed the mode's fade-to-black.
    seam.house._rt.off_ready["crystal"] = seam.clock.now
    seam.house._rt.phase = seam.house.PHASE_RESTING
    _run(_settle(seam.hf))
    assert device_output.withheld().get("crystal") == "lent: lent to someone else"
    # lent, not switched off: only the lend's own {"live": False}, never
    # the power-off write a mode-off fixture would otherwise get.
    assert [p for d, p in seam.posts if d == "crystal"] == [{"live": False}]
    assert seam.state["crystal"]["on"] is True


# ═══ 3b. a mode-off fixture is never switched on while activating ═════════

def test_a_plan_off_fixture_is_never_switched_on_during_activation(seam):
    """The dining-table flash (2026-10-05): house.py's own fade/off_ready
    hasn't landed this fixture in mode_off_devices() yet — because this
    harness's house.tick is a no-op, exactly as it never does — so
    house_fixtures must not guess it ON in the meantime. Every OTHER
    fixture the mode doesn't plan to power off is still switched on."""
    seam.set_mode("Away", fixtures=[
        FixtureHook(target=HouseTarget(kind="fixture", id="crystal"), off=True)])
    _run(_settle(seam.hf))
    assert all(did != "crystal" for did, _payload in seam.posts), \
        "a plan-off fixture must never be switched on as a side effect"
    assert "crystal" not in seam.hf._rt.applied
    from fx import device_output
    assert "crystal" not in device_output.withheld()
    # the rest of the room still comes up normally
    written = {did for did, _p in seam.posts}
    assert written == SWITCHED - {"crystal"}


def test_a_plan_off_fixture_that_was_already_on_is_never_re_asserted_on(seam):
    """The same race with the fixture already reporting ON before the
    take: it must go straight to its eventual fade/off, never an extra ON
    write first."""
    seam.state["crystal"]["on"] = True
    seam.set_mode("Away", fixtures=[
        FixtureHook(target=HouseTarget(kind="fixture", id="crystal"), off=True)])
    _run(_settle(seam.hf))
    assert all(did != "crystal" for did, _payload in seam.posts)


def test_a_plan_off_fixture_still_gets_power_once_the_music_show_has_the_room(seam):
    """mode_power_off_scope() deliberately ignores phase (its own
    docstring) — but the pending-power-off branch it feeds must still
    defer to the music phase, where house.py's own `_hand_in()` keeps
    every fixture powered and streamed for the show."""
    from fx import device_output
    seam.set_mode("Away", fixtures=[
        FixtureHook(target=HouseTarget(kind="fixture", id="crystal"), off=True)])
    seam.house._rt.phase = seam.house.PHASE_MUSIC
    _run(_settle(seam.hf))
    assert ("crystal", {"on": True}) in seam.posts
    assert "crystal" not in device_output.withheld()


def test_a_mode_off_fixture_held_by_the_light_show_still_gets_power(seam):
    """The sibling exemption on the `mode_off` branch two lines above
    (`not _show_holds_visible(did)`) must reach the pending-power-off
    branch too: `mode_off_devices()` is always a subset of
    `mode_power_off_scope()`, so a Steady-held fixture that already IS in
    `mode_off` would otherwise fall straight into the pending branch's own
    unconditional "continue" (no action) instead of its own exemption's
    TARGET_ON."""
    from fx import device_output
    from spectra.models.light_show import DeviceHold
    from spectra.services import show_store
    seam.set_mode("Away", fixtures=[
        FixtureHook(target=HouseTarget(kind="fixture", id="crystal"), off=True)])
    seam.house._rt.off_ready["crystal"] = seam.clock.now
    seam.house._rt.phase = seam.house.PHASE_RESTING
    show_store.state().holds["crystal"] = DeviceHold(
        device_id="crystal", state="steady", color=[255, 0, 0])
    try:
        _run(_settle(seam.hf))
        assert "crystal" not in device_output.withheld()
        assert ("crystal", {"on": True}) in seam.posts
    finally:
        show_store.state().holds.pop("crystal", None)


# ═══ 4. on / off ════════════════════════════════════════════════════════════

def test_off_withholds_then_leaves_realtime_then_powers_down(seam):
    from fx import device_output
    seam.set_mode()
    _run(_settle(seam.hf))
    seam.posts.clear()
    seam.hf.set_fixture("Crystal", power="off")      # by NAME
    _run(_settle(seam.hf))
    assert device_output.withheld().get("crystal") == "switched off"
    assert [p for d, p in seam.posts if d == "crystal"] == [
        {"live": False}, {"on": False}]
    assert seam.state["crystal"]["on"] is False
    assert seam.state["crystal"]["bri"] == 34
    assert seam.hf._rt.applied["crystal"].outcome == "landed"


def test_on_writes_power_before_the_stream(seam):
    from fx import device_output

    async def scenario():
        seam.set_mode()
        seam.hf.set_fixture("crystal", power="off")
        await _settle(seam.hf)
        seam.posts.clear()
        gate = asyncio.Event()
        seam.gates["crystal"] = gate
        seam.hf.set_fixture("crystal", power="on")
        await seam.hf.tick()
        await asyncio.sleep(0)
        assert "crystal" in device_output.withheld()
        gate.set()
        await _settle(seam.hf)
        assert "crystal" not in device_output.withheld()
        assert seam.posts == [("crystal", {"on": True})]
    _run(scenario())


def test_a_hue_area_cannot_be_switched_off_here(seam):
    res = seam.hf.set_fixture("hue-lights", power="off")
    assert res["status"] == "invalid"
    res = seam.hf.set_fixture("nope", power="off")
    assert res["status"] == "unknown_fixture"


def test_a_name_naming_two_fixtures_is_refused(seam):
    seam.host.devices["porch-rail"].name = "Crystal"
    dev, why = seam.hf.resolve_fixture("crystal ")
    assert dev is not None and dev["id"] == "crystal"      # the id wins
    dev, why = seam.hf.resolve_fixture("CRYSTAL")
    assert dev is None and "2 fixtures" in why


# ═══ 5. scope ═══════════════════════════════════════════════════════════════

def test_a_fixture_outside_the_take_is_never_written(seam):
    from fx import device_output
    seam.host._scope = {"tv-backlight", "sconce-kitchen-left", "sconce-kitchen-right"}
    seam.set_mode()
    seam.hf.set_fixture("crystal", power="off")
    _run(_settle(seam.hf))
    written = {d for d, _ in seam.posts}
    assert "crystal" not in written and "porch-rail" not in written
    assert "crystal" not in device_output.withheld()
    assert written == {"sconce-kitchen-left", "sconce-kitchen-right"}


# ═══ 6. hand-back ═══════════════════════════════════════════════════════════

def test_clearing_the_mode_switches_back_on_what_we_switched_off(seam):
    from fx import device_output
    seam.set_mode()
    seam.hf.set_fixture("crystal", power="off")
    _run(_settle(seam.hf))
    seam.posts.clear()
    st = seam.store.state()
    st.mode_id = None
    seam.store.save_state()
    _run(_settle(seam.hf))
    assert seam.posts == [("crystal", {"on": True})]
    assert device_output.withheld() == {}
    assert "crystal" not in seam.hf._rt.applied


# ═══ 7. recheck ═════════════════════════════════════════════════════════════

def test_recheck_refinds_and_reapplies_when_the_sconce_answers(seam):
    async def scenario():
        seam.set_mode()
        await _settle(seam.hf)
        seam.posts.clear()
        seam.state["sconce-kitchen-left"].update({"on": True, "bri": 128})
        seam.reach["after"] = 2          # boots on the third ask
        res = seam.hf.recheck(["sconce-kitchen-left", "Sconce, Kitchen, Right",
                               "nope"])
        assert res["status"] == "rechecking"
        assert res["fixtures"] == ["sconce-kitchen-left", "sconce-kitchen-right"]
        assert res["unknown"][0]["fixture"] == "nope"
        while seam.hf._rt.recheck_tasks:
            await asyncio.gather(*seam.hf._rt.recheck_tasks.values())
        await _settle(seam.hf)
        return res
    _run(scenario())
    rc = seam.hf.status()["rechecks"]
    assert rc["sconce-kitchen-left"]["state"] == "found"
    assert "sconce-kitchen-left" in seam.relocated
    # its power is re-sent; its boot-preset brightness (128) is left alone —
    # it is Home Assistant's (or the fixture's own)
    assert ("sconce-kitchen-left", {"on": True}) in seam.posts
    assert seam.state["sconce-kitchen-left"]["bri"] == 128
    _no_bri(seam)


def test_recheck_gives_up_after_its_window(seam):
    async def scenario():
        seam.set_mode()
        seam.reach["after"] = 10 ** 6
        seam.hf.recheck(["porch-rail"])
        task = seam.hf._rt.recheck_tasks["porch-rail"]
        # let it try a couple of times, then move the clock past the window
        for _ in range(5):
            await asyncio.sleep(0)
        seam.clock.now += seam.hf.RECHECK_WINDOW_S + 1
        await task
    _run(scenario())
    assert seam.hf.status()["rechecks"]["porch-rail"]["state"] == "not_found"


def test_recheck_outside_the_take_and_room_not_ours(seam):
    async def scenario():
        seam.host._scope = {"tv-backlight"}
        res = seam.hf.recheck(["sconce-kitchen-left"])
        assert res["outside_take"] == ["sconce-kitchen-left"]
        assert res["status"] == "nothing_to_recheck"
        seam.refusal[0] = "the room is released"
        res = seam.hf.recheck(["tv-backlight"])
        assert res["status"] == "skipped"
    _run(scenario())
    assert seam.reach["calls"] == 0


# ═══ 8. phase 3: a mode's "off" is no stream ════════════════════════════════

def test_a_modes_off_is_withheld_and_powered_down(seam, monkeypatch):
    from fx import device_output
    seam.set_mode()
    _run(_settle(seam.hf))
    seam.posts.clear()
    monkeypatch.setattr(seam.house, "mode_off_devices",
                        lambda: {"porch-rail": "Night light"})
    _run(_settle(seam.hf))
    assert device_output.withheld().get("porch-rail") == "switched off"
    assert [p for d, p in seam.posts if d == "porch-rail"] == [
        {"live": False}, {"on": False}]
    view = [f for f in seam.hf.status()["fixtures"] if f["device"] == "porch-rail"][0]
    assert view["why"] == "house mode 'Night light' has it off"
    # the next mode has it on again: power on, then the stream
    seam.posts.clear()
    monkeypatch.setattr(seam.house, "mode_off_devices", lambda: {})
    _run(_settle(seam.hf))
    assert "porch-rail" not in device_output.withheld()
    assert [p for d, p in seam.posts if d == "porch-rail"] == [{"on": True}]


def test_a_light_show_steady_hold_wins_over_a_modes_off(seam, monkeypatch):
    from fx import device_output
    from spectra.models.light_show import DeviceHold
    from spectra.services import show_store
    seam.set_mode()
    monkeypatch.setattr(seam.house, "mode_off_devices",
                        lambda: {"porch-rail": "Away"})
    show_store.state().holds["porch-rail"] = DeviceHold(
        device_id="porch-rail", state="steady", color=[255, 0, 0])
    try:
        _run(_settle(seam.hf))
        assert "porch-rail" not in device_output.withheld()
        show_store.state().holds["porch-rail"] = DeviceHold(
            device_id="porch-rail", state="dark")
        _run(_settle(seam.hf))
        assert device_output.withheld().get("porch-rail") == "switched off", \
            "a Dark hold shows nothing either — the off may stand"
    finally:
        show_store.state().holds.pop("porch-rail", None)


# ═══ 9. phase 3: mains off — no stream and no search ════════════════════════

def test_mains_off_is_recorded_whatever_the_room_and_acted_on_only_with_a_mode(seam):
    from fx import device_output
    res = seam.hf.set_mains(["sconce-kitchen-left", "Sconce, Kitchen, Right"], False)
    assert res["status"] == "recorded" and res["acting"] is False
    assert set(seam.store.state().mains_off) == {"sconce-kitchen-left",
                                                 "sconce-kitchen-right"}
    _run(_settle(seam.hf))
    assert device_output.withheld() == {}, "no mode: recorded, not acted on"
    assert seam.hf.mains_off_acting() == {}
    seam.set_mode()
    _run(_settle(seam.hf))
    wh = device_output.withheld()
    assert wh.get("sconce-kitchen-left") == "mains off"
    assert wh.get("sconce-kitchen-right") == "mains off"
    assert set(seam.hf.mains_off_acting()) == {"sconce-kitchen-left",
                                               "sconce-kitchen-right"}
    # nothing is written to a fixture with no power, not even a read
    assert all(d not in ("sconce-kitchen-left", "sconce-kitchen-right")
               for d, _ in seam.posts)


def test_mains_on_clears_it_and_refinds_the_fixture(seam):
    from fx import device_output

    async def scenario():
        seam.set_mode()
        seam.hf.set_mains(["sconce-kitchen-left"], False)
        await _settle(seam.hf)
        assert "sconce-kitchen-left" in device_output.withheld()
        res = seam.hf.set_mains(["sconce-kitchen-left"], True)
        assert res["status"] == "recorded"
        assert res["recheck"]["status"] == "rechecking"
        while seam.hf._rt.recheck_tasks:
            await asyncio.gather(*list(seam.hf._rt.recheck_tasks.values()),
                                 return_exceptions=True)
        await _settle(seam.hf)
        assert "sconce-kitchen-left" not in device_output.withheld()
        assert seam.store.state().mains_off == {}
        assert ("sconce-kitchen-left", {"on": True}) in seam.posts
    _run(scenario())


def test_a_recheck_says_the_mains_are_on_even_with_the_room_released(seam):
    seam.hf.set_mains(["sconce-kitchen-left"], False)
    seam.refusal[0] = "the room is released"
    res = seam.hf.recheck(["sconce-kitchen-left"])
    assert res["status"] == "skipped"
    assert seam.store.state().mains_off == {}, "the fact is recorded anyway"


def test_a_missed_mains_on_is_caught_by_the_knock(seam):
    from fx import device_output

    async def scenario():
        seam.set_mode()
        seam.reach["after"] = 10 ** 6          # silent while unpowered
        seam.hf.set_mains(["sconce-kitchen-left"], False)
        await _settle(seam.hf)
        seam.clock.now += seam.hf.MAINS_KNOCK_S - 1
        await _settle(seam.hf)
        assert seam.reach["calls"] == 0, "no knock before MAINS_KNOCK_S"
        seam.clock.now += 2
        await _settle(seam.hf)
        assert seam.reach["calls"] == 1, "one knock, never a search"
        assert "sconce-kitchen-left" in device_output.withheld()
        seam.reach["after"] = 0                # its mains came on, HA silent
        seam.clock.now += seam.hf.MAINS_KNOCK_S + 1
        await _settle(seam.hf)
        await _settle(seam.hf)
        assert seam.store.state().mains_off == {}
        assert "sconce-kitchen-left" not in device_output.withheld()
    _run(scenario())


def test_an_unknown_mains_fixture_is_named(seam):
    res = seam.hf.set_mains(["nope"], False)
    assert res["status"] == "invalid" and res["unknown"][0]["fixture"] == "nope"
    res = seam.hf.set_mains([], False)
    assert res["status"] == "invalid"


def test_a_switch_off_never_carries_a_brightness(seam, monkeypatch):
    """The retired soft power dimmed to {"bri": 1} first; a switch-off is
    now {"live": false} then {"on": false} and nothing else."""
    seam.set_mode()
    _run(_settle(seam.hf))
    seam.posts.clear()
    seam.state["porch-rail"]["on"] = False         # HA switched it off already
    monkeypatch.setattr(seam.house, "mode_off_devices",
                        lambda: {"porch-rail": "Away"})
    _run(_settle(seam.hf))
    writes = [p for d, p in seam.posts if d == "porch-rail"]
    assert writes == [{"live": False}, {"on": False}]


def test_a_restart_keeps_a_mode_off_fixture_withheld_from_the_first_pass(seam):
    """house_restart pre-installs the mode's switched-off WLEDs before the
    house layer's first pass: the fixtures half never switches them back on
    for the second before the mode is re-entered."""
    from fx import device_output
    seam.set_mode()
    seam.house.preinstall_off(["porch-rail"])
    assert seam.house.mode_off_devices() == {"porch-rail": "Standard"}
    _run(_settle(seam.hf))
    assert device_output.withheld().get("porch-rail") == "switched off"



# ═══ 10. phase 3: a release hands back what Spectra switched on ═════════════

def _release(seam):
    seam.refusal[0] = "the room is released"
    seam.released[0] = True


def test_a_fixture_that_was_off_before_the_take_is_off_after_the_release(seam):
    """2026-10-05: a take switched his dining-table under-glow on and
    nothing switched it back off — River's restore does not capture it.
    Spectra remembers what it found before its first write and puts it
    back when the room is released."""
    seam.state["porch-rail"].update({"on": False, "bri": 40})
    seam.set_mode()
    _run(_settle(seam.hf))
    assert seam.state["porch-rail"]["on"] is True          # owned: switched on
    before = seam.store.state().pre_take["porch-rail"]
    assert before["on"] is False and "bri" not in before
    assert seam.store.state().pre_take["crystal"]["on"] is True
    _release(seam)

    async def release_pass():
        await seam.hf.tick()
        assert seam.hf._rt.handback_task is not None
        await seam.hf._rt.handback_task
    _run(release_pass())
    assert seam.ip_posts == [("porch-rail", {"on": False})], \
        "power only, and only where Spectra's own switch changed it"
    assert seam.state["porch-rail"]["on"] is False
    assert seam.state["porch-rail"]["bri"] == 40
    assert seam.state["crystal"]["on"] is True and seam.state["crystal"]["bri"] == 34
    assert seam.store.state().pre_take == {}
    assert seam.store.state().power_applied == {}, \
        "a released room starts fresh: the next take writes the mode's power"
    handed = seam.hf.status()["handed_back"]
    assert {h["device"] for h in handed} == {"porch-rail"}
    assert all(h["outcome"] == "landed" for h in handed)


def test_the_first_reading_wins_until_it_is_handed_back(seam):
    seam.state["porch-rail"].update({"on": False, "bri": 40})
    seam.set_mode()
    _run(_settle(seam.hf))
    seam.hf._rt.applied.clear()                    # a second pass re-writes
    _run(_settle(seam.hf))
    assert seam.store.state().pre_take["porch-rail"]["on"] is False


def test_a_restart_or_a_handover_hands_nothing_back(seam):
    """Only a RELEASE hands back: a restart keeps the picture, and a
    handover to the older SpotFX process needs the fixtures on."""
    seam.state["porch-rail"].update({"on": False, "bri": 40})
    seam.set_mode()
    _run(_settle(seam.hf))
    seam.refusal[0] = "SPECTRA's live light stack is not up"   # not released
    _run(_settle(seam.hf))
    assert seam.ip_posts == []
    assert "porch-rail" in seam.store.state().pre_take


def test_a_fixture_that_does_not_confirm_is_retried_then_dropped_and_named(seam):
    async def scenario():
        seam.state["porch-rail"].update({"on": False, "bri": 40})
        seam.set_mode()
        await _settle(seam.hf)
        seam.unreachable_ips.add("porch-rail")
        _release(seam)
        for _ in range(seam.hf.HANDBACK_ATTEMPTS + 1):
            await seam.hf.tick()
            if seam.hf._rt.handback_task:
                await seam.hf._rt.handback_task
        assert "porch-rail" not in seam.store.state().pre_take
        failed = [h for h in seam.hf.status()["handed_back"] if h["device"] == "porch-rail"]
        assert failed and failed[0]["outcome"] == "failed"
        assert len([p for d, p in seam.ip_posts if d == "porch-rail"]) == seam.hf.HANDBACK_ATTEMPTS
    _run(scenario())


# ═══ 11. duplicate hardware (sconce-flicker-tv-mode, 2026-10-07) ════════════

def _add_duplicate_sconce(seam, monkeypatch, *, mac="020000000001",
                          in_mode_off=False):
    """Mirrors his real fx-live config: the left sconce exists twice —
    `sconce-kitchen-left` (the real row, backs a virtual, same MAC) and
    `sconce-kitchen-left-1` (the duplicate row, backs nothing). The real
    row's virtual is the room's own ground truth, so it is `in_use`; the
    duplicate's own virtual is deliberately NOT in that ground truth."""
    from spectra.services import room_topology

    host = seam.host
    host.devices["sconce-kitchen-left"].hardware_id = mac
    host.devices["sconce-kitchen-left-1"] = FakeDev(
        "sconce-kitchen-left-1", "Sconce, Kitchen, Left", hardware_id=mac)
    host.virtuals["v-sconce-left"] = FakeVirtual(
        [("sconce-kitchen-left", 0, 10)])
    if not in_mode_off:
        host.virtuals["v-sconce-left-1"] = FakeVirtual(
            [("sconce-kitchen-left-1", 0, 10)])
    seam.state["sconce-kitchen-left-1"] = {"on": True, "bri": 34, "live": True}
    monkeypatch.setattr(room_topology, "genuinely_driven_virtual_ids",
                        lambda: {"v-sconce-left"})


def test_the_duplicate_row_gets_no_write_while_the_real_row_is_mode_off(
        seam, monkeypatch):
    """The reproduction: TV mode's own off list names the REAL row only;
    the duplicate — same hardware, backing no virtual — must never be
    held on while its twin is switched off, and the mode must settle
    with no further flicker."""
    from fx import device_output
    _add_duplicate_sconce(seam, monkeypatch)
    seam.set_mode("TV", fixtures=[
        FixtureHook(target=HouseTarget(kind="fixture", id="sconce-kitchen-left"),
                    off=True)])
    seam.house._rt.off_ready["sconce-kitchen-left"] = seam.clock.now
    seam.house._rt.phase = seam.house.PHASE_RESTING
    _run(_settle(seam.hf))
    assert all(did != "sconce-kitchen-left-1" for did, _p in seam.posts), \
        "the duplicate must never be written to at all"
    assert device_output.withheld().get("sconce-kitchen-left") == "switched off"
    assert "sconce-kitchen-left-1" not in device_output.withheld()
    assert seam.state["sconce-kitchen-left"]["on"] is False
    # a pass an hour later changes nothing for either row
    seam.posts.clear()
    seam.clock.now += 3600
    _run(_settle(seam.hf))
    assert all(did != "sconce-kitchen-left-1" for did, _p in seam.posts)


def test_the_duplicate_stays_ignored_even_when_also_named_in_the_mode(
        seam, monkeypatch):
    """The interim TV-mode fix (already applied live) adds the duplicate
    row to the SAME mode's off list — the code fix must still ignore it
    (never write to it) rather than erroring or double-handling it, and
    virtual membership must keep outranking being merely named in a
    mode."""
    from fx import device_output
    _add_duplicate_sconce(seam, monkeypatch, in_mode_off=True)
    seam.set_mode("TV", fixtures=[
        FixtureHook(target=HouseTarget(kind="fixture", id="sconce-kitchen-left"),
                    off=True),
        FixtureHook(target=HouseTarget(kind="fixture", id="sconce-kitchen-left-1"),
                    off=True)])
    seam.house._rt.off_ready["sconce-kitchen-left"] = seam.clock.now
    seam.house._rt.off_ready["sconce-kitchen-left-1"] = seam.clock.now
    seam.house._rt.phase = seam.house.PHASE_RESTING
    _run(_settle(seam.hf))
    assert all(did != "sconce-kitchen-left-1" for did, _p in seam.posts)
    assert "sconce-kitchen-left-1" not in device_output.withheld()


def test_an_unrelated_fixture_sharing_no_hardware_id_or_name_is_unaffected(
        seam, monkeypatch):
    """A genuinely unrelated fixture elsewhere in the room — no shared MAC,
    no shared name/type with the duplicate pair, backing its own virtual —
    must still be held on normally while the duplicate is ignored."""
    _add_duplicate_sconce(seam, monkeypatch)
    seam.set_mode()
    _run(_settle(seam.hf))
    assert all(did != "sconce-kitchen-left-1" for did, _p in seam.posts)
    assert ("porch-rail", {"on": True}) in seam.posts


def test_the_duplicate_warning_logs_once_not_every_tick(seam, monkeypatch, caplog):
    import logging
    from spectra.services import house_fixtures as hf_mod
    _add_duplicate_sconce(seam, monkeypatch)
    seam.set_mode()
    with caplog.at_level(logging.WARNING, logger=hf_mod.logger.name):
        _run(_settle(seam.hf, passes=3))
    warnings = [r for r in caplog.records
                if "sconce-kitchen-left-1 is a duplicate of" in r.getMessage()]
    assert len(warnings) == 1


# ═══ 12. HOUS-310-1 fix 2: recheck defers while a hold is active ═══════════

def test_mains_on_defers_the_recheck_while_a_hold_is_active_then_runs_it(
        seam, monkeypatch):
    """A night, capture run or camera/colour preview holds the room: the
    relocate/re-init must not start over the top of its own choreography.
    The mains fact is still recorded; only the search is held back. Once
    the hold ends, the deferred recheck runs on its own — no second call
    from Home Assistant needed.

    FAILS ON c931c38: `recheck()` there starts `_recheck_one` (relocate +
    re-init) unconditionally, so `seam.hf._rt.recheck_tasks` is non-empty
    immediately, hold or not."""
    from spectra.services import show_output

    hold = ["a night run is in progress"]
    monkeypatch.setattr(show_output, "standdown_reason", lambda: hold[0])

    async def scenario():
        seam.set_mode()
        await _settle(seam.hf)
        seam.posts.clear()
        seam.relocated.clear()
        seam.reinited.clear()

        res = seam.hf.set_mains(["sconce-kitchen-left"], True)
        assert res["recheck"]["status"] == "deferred"
        assert res["recheck"]["reason"] == hold[0]
        assert res["recheck"]["fixtures"] == ["sconce-kitchen-left"]
        # NOTHING STARTED — no recheck task, no relocate, no re-init.
        assert seam.hf._rt.recheck_tasks == {}
        assert seam.relocated == [] and seam.reinited == []
        assert seam.hf._rt.deferred_recheck == {"sconce-kitchen-left"}
        watcher = seam.hf._rt.deferred_watcher_task
        assert watcher is not None

        # The hold stays up for a few of the watcher's own polls — still
        # nothing starts.
        for _ in range(3):
            await asyncio.sleep(0)
        assert seam.hf._rt.recheck_tasks == {}
        assert seam.relocated == []

        # THE HOLD ENDS. The sconce "moved" — its driver needs re-init too.
        seam.state["sconce-kitchen-left"].update({"on": True, "bri": 128})
        seam.reach["after"] = 0
        hold[0] = None

        await watcher
        while seam.hf._rt.recheck_tasks:
            await asyncio.gather(*list(seam.hf._rt.recheck_tasks.values()),
                                 return_exceptions=True)
        await _settle(seam.hf)

    _run(scenario())
    assert "sconce-kitchen-left" in seam.relocated, (
        "the hold cleared but the deferred recheck never ran")
    assert seam.hf.status()["rechecks"]["sconce-kitchen-left"]["state"] == "found"
    assert seam.hf._rt.deferred_recheck == set()
    assert ("sconce-kitchen-left", {"on": True}) in seam.posts


def test_a_plain_recheck_also_defers_while_a_hold_is_active(seam, monkeypatch):
    """`POST /house/recheck` reaches the same gate as mains-on — both call
    `house_fixtures.recheck()`, so there is exactly one place this can be
    gotten wrong."""
    from spectra.services import show_output
    monkeypatch.setattr(show_output, "standdown_reason",
                        lambda: "a camera run is measuring the room")

    async def scenario():
        seam.set_mode()
        await _settle(seam.hf)
        res = seam.hf.recheck(["porch-rail"])
        assert res["status"] == "deferred"
        assert res["fixtures"] == ["porch-rail"]
        assert seam.hf._rt.recheck_tasks == {}
    _run(scenario())


def test_a_mains_off_after_deferral_is_never_undone_by_the_watcher(
        seam, monkeypatch):
    """House's round-2 read: `set_mains(off)` cancels a RUNNING recheck task
    but used to leave the id in `_rt.deferred_recheck` — so a sconce turned
    off mid-hold (his 2-6am restart sequence: HA sends mains on, deferred;
    the night ends, the hold clears, River's bedtime baseline then turns the
    sconce mains off) could have its id picked up by the watcher the moment
    the hold clears, which relocates/re-inits it and `_clear_mains_off`
    records the mains as ON again — wrong, the sconce has no power.

    FAILS ON fe7852b1: the deferred id survives the mains-off, and the
    watcher runs a recheck on it once the hold ends."""
    from spectra.services import show_output
    hold = ["a night run is in progress"]
    monkeypatch.setattr(show_output, "standdown_reason", lambda: hold[0])

    async def scenario():
        seam.set_mode()
        await _settle(seam.hf)
        seam.posts.clear()
        seam.relocated.clear()
        seam.reinited.clear()

        res = seam.hf.set_mains(["sconce-kitchen-left"], True)
        assert res["recheck"]["status"] == "deferred"
        assert seam.hf._rt.deferred_recheck == {"sconce-kitchen-left"}

        # Home Assistant now reports the sconce mains OFF, still mid-hold.
        off = seam.hf.set_mains(["sconce-kitchen-left"], False)
        assert off["status"] == "recorded"
        assert seam.hf._rt.deferred_recheck == set(), (
            "a mains-off must drop the id from the deferred set at once")

        # THE HOLD ENDS.
        hold[0] = None
        watcher = seam.hf._rt.deferred_watcher_task
        if watcher is not None:
            await watcher
        for _ in range(3):
            await asyncio.sleep(0)
        await _settle(seam.hf)

    _run(scenario())
    assert seam.relocated == [] and seam.reinited == [], (
        "the watcher ran a recheck on a sconce reading mains off")
    assert "sconce-kitchen-left" in seam.store.state().mains_off, (
        "the mains-off fact must still stand")


def test_a_running_recheck_defers_once_a_hold_starts_mid_loop(
        seam, monkeypatch):
    """House's round-2 item 3: the new gate only ever stopped a recheck from
    STARTING. His sconce's own window-power-on can start a recheck a beat
    before `night_run.current` exists, so a `_recheck_one` task can already
    be looping when the hold begins — and before this fix it kept relocating
    and re-initializing on every poll regardless, over the top of the
    night's own choreography. `_recheck_one` now re-asks the hold before
    each pass and hands the fixture to the deferred-recheck watcher instead.

    FAILS ON fe7852b1: `_recheck_one` never asks `show_output.
    standdown_reason()`, so it keeps relocating after the hold starts."""
    from spectra.services import show_output
    hold = [None]
    monkeypatch.setattr(show_output, "standdown_reason", lambda: hold[0])
    seam.reach["after"] = 1000  # never answers on its own in this test

    async def scenario():
        seam.set_mode()
        await _settle(seam.hf)
        seam.posts.clear()
        seam.relocated.clear()
        seam.reinited.clear()

        res = seam.hf.recheck(["sconce-kitchen-left"])
        assert res["status"] == "rechecking"
        for _ in range(5):
            await asyncio.sleep(0)
        assert seam.relocated, "the recheck never even started relocating"
        assert seam.hf._rt.recheck_tasks, (
            "the recheck task ended before the hold began")

        # THE HOLD STARTS mid-recheck.
        hold[0] = "a night run is in progress"
        for _ in range(5):
            await asyncio.sleep(0)

        assert seam.hf._rt.recheck_tasks == {}, (
            "the recheck kept running after a hold started mid-loop")
        assert seam.hf._rt.deferred_recheck == {"sconce-kitchen-left"}

        relocated_at_hold = len(seam.relocated)
        for _ in range(5):
            await asyncio.sleep(0)
        assert len(seam.relocated) == relocated_at_hold, (
            "the recheck relocated again after being deferred")

        # THE HOLD ENDS. The deferred watcher runs the real recheck.
        hold[0] = None
        seam.reach["after"] = 0
        watcher = seam.hf._rt.deferred_watcher_task
        assert watcher is not None
        await watcher
        while seam.hf._rt.recheck_tasks:
            await asyncio.gather(*list(seam.hf._rt.recheck_tasks.values()),
                                 return_exceptions=True)
        await _settle(seam.hf)

    _run(scenario())
    assert seam.hf.status()["rechecks"]["sconce-kitchen-left"]["state"] == "found"
