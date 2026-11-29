"""THE HOUSE-MODE HAND-OVER MUST BE ONE CLEAN FADE ON THE 1D STRIPS.

The Admiral, 2026-11-29: "When I change from house mode on to off and vice
versa, the 1d strips like TV Backlight get really flashy and stroby. I
think there I something wrong with how it transitions."

MEASURED on the live room that day (both strips polled at 2.5 Hz through
four switches of the cutover switch, `data/house-toggle-strobe/report.md`):
`/json/info` stayed `live: true, lm: "DDP", lip: <Serenity>` on the TV
backlight AND the porch rail for every switch — no realtime dropout, no
preset revert, no second source, no power write, no brightness write. The
ONE thing that moved on the 1D strips was their frame rate, as a step:

  * the porch rail / dining table virtual   49 fps -> 8.5 and back
  * the TV backlight's virtual (tv-mapper)  25 fps -> 17.5 and back
  * the crystal                             unchanged, 23-25 throughout

— because his Standard mode asks 10 fps of the single-pixel fixtures and
20 of the TV backlight's virtual (both BELOW the devices' configured rates)
while asking 60 of a crystal configured at 30 (so no cap of its own ever
bites). That is exactly the 1D-only asymmetry he reported, and it has two
defects behind it, one on each side of the seam:

  1. house.py pushed the mode's resting caps at the FIRST INSTANT of the
     entry, so the scene crossfade, the base fade, the colour-set glide
     and the motion glide — the hand-over itself — were rendered at the
     mode's resting rate instead of the room's own.
  2. fx/devices/__init__.py released every frame its per-device timing
     delay still held on the next arrival, so the rate STEP flushed each
     fixture's whole backlog back-to-back: ~97 ms of motion on the porch
     rail, ~75 ms on the TV backlight, in one burst.

The proofs below hold both: the caps wait for the glide and are dropped
unpushed if the layer steps down inside it, and no arrival ever flushes
more than one frame however hard the rate moves.
"""
from __future__ import annotations

import asyncio
import collections

import pytest

from spectra.models.house_mode import FixtureHook, HouseTarget

pytest.importorskip("numpy")


def _run(coro):
    return asyncio.run(coro)


# ═══ 1. the caps wait for the glide (house.py) ══════════════════════════════
#
# The `world` fixture, its `_mode` builder and its fake clock belong to
# tests/test_house_lighting.py, which owns the resting layer's proofs; this
# file imports them rather than building a second house harness.

from test_house_lighting import _mode, world  # noqa: E402,F401


def _caps():
    from fx import device_rate
    return device_rate.caps()


def test_the_resting_caps_wait_for_the_entry_glide(world):
    """The hand-over INTO a mode is rendered at the room's full rate: no
    cap is in force for the length of the glide, and the mode's own
    ceiling lands once it is over."""
    _mode(world, "Standard",
          fixtures=[FixtureHook(target=HouseTarget(kind="category", id="Singles"),
                                fps=10)],
          transitions={"button_glide_s": 5})
    _run(world.house.set_mode(mode="Standard", source="spectra", glide_s=5))
    assert _caps() == {}, "the glide must not be rendered at the resting rate"
    status = world.house.status_dict()["fixtures"]
    assert status["caps_in_s"] == pytest.approx(5.0, abs=0.01)
    assert status["caps_waiting"]["dev-porch"] == 10.0

    world.clock.now += 2.0                      # still inside the glide
    _run(world.house.tick())
    assert _caps() == {}
    assert world.house.status_dict()["fixtures"]["caps_in_s"] == pytest.approx(3.0, abs=0.01)

    world.clock.now += 3.1                      # the glide is over
    _run(world.house.tick())
    assert _caps()["dev-porch"] == 10.0
    assert "caps_in_s" not in world.house.status_dict()["fixtures"]


def test_switching_the_house_off_inside_the_glide_never_pushes_the_caps(world,
                                                                        monkeypatch):
    """The exact toggle he reported: on, then straight back off. The caps
    the entry deferred are owed to nobody and must never land afterwards —
    the way out is a full-rate fade like the way in."""
    _mode(world, "Standard", fixtures=[FixtureHook(fps=10)],
          transitions={"button_glide_s": 5})
    _run(world.house.set_mode(mode="Standard", source="spectra", glide_s=5))
    assert _caps() == {}

    world.clock.now += 1.0
    monkeypatch.setattr(world.house, "gate",
                        lambda: ("off", world.house.SWITCHED_OFF))
    _run(world.house.tick())
    assert world.house.status_dict()["phase"] == "inactive"
    assert _caps() == {}

    world.clock.now += 60.0                     # long past when they were due
    _run(world.house.tick())
    assert _caps() == {}, "a deferred cap landed on a room the mode no longer drives"


def test_the_music_handing_in_inside_the_glide_drops_the_deferred_caps(world):
    """Same hold one axis over: a "show" mode handing the room to the music
    mid-glide must not have its resting ceiling arrive on the show."""
    _mode(world, "Standard", music="show", fixtures=[FixtureHook(fps=10)],
          transitions={"button_glide_s": 5})
    _run(world.house.set_mode(mode="Standard", source="spectra", glide_s=5))
    assert _caps() == {}
    world.state["playing"] = True
    _run(world.house.tick())
    assert world.house.status_dict()["phase"] == "music"
    world.clock.now += 60.0
    _run(world.house.tick())
    assert _caps() == {}


def test_standby_inside_the_glide_drops_the_deferred_caps(world, monkeypatch):
    _mode(world, "Standard", fixtures=[FixtureHook(fps=10)],
          transitions={"button_glide_s": 5})
    _run(world.house.set_mode(mode="Standard", source="spectra", glide_s=5))
    monkeypatch.setattr(world.house, "gate",
                        lambda: ("standby", "a preview is holding the room"))
    _run(world.house.tick())
    world.clock.now += 60.0
    _run(world.house.tick())
    assert _caps() == {}, "a capture must get the full rate"


def test_an_energy_edit_inside_the_glide_replaces_what_is_waiting(world):
    """`reapply()` re-resolves the caps now; inside a glide it may only
    change what is WAITING, never land on the transition."""
    from spectra.models.house_mode import HouseEnergy, HouseSettings
    from spectra.services import house_store
    _mode(world, "Standard", transitions={"button_glide_s": 5})
    _run(world.house.set_mode(mode="Standard", source="spectra", glide_s=5))
    assert _caps() == {}
    house_store.put_settings(HouseSettings(energy=HouseEnergy(
        resting_fps={"Matrix": 12, "Singles": 4})))
    _run(world.house.reapply())
    assert _caps() == {}, "the energy edit landed on the glide"
    world.clock.now += 5.1
    _run(world.house.tick())
    assert _caps() == {"dev-crystal": 12.0, "dev-porch": 4.0}


def test_a_mode_with_no_caps_at_all_defers_nothing(world):
    """The control: with the resting table emptied and no fixture fps, the
    deferral is invisible — nothing is waiting and nothing is pushed."""
    from spectra.models.house_mode import HouseEnergy, HouseSettings
    from spectra.services import house_store
    house_store.put_settings(HouseSettings(energy=HouseEnergy(resting_fps={})))
    _mode(world, "Standard", transitions={"button_glide_s": 5})
    _run(world.house.set_mode(mode="Standard", source="spectra", glide_s=5))
    world.clock.now += 5.1
    _run(world.house.tick())
    assert _caps() == {}
    assert "caps_in_s" not in world.house.status_dict().get("fixtures", {})


# ═══ 2. a frame-rate change may not burst the timing buffer ═════════════════

class _Flushed:
    """A device whose per-frame emits are recorded, driven through the real
    `_flush_timed` with a real per-device delay."""

    def __init__(self, delay_s: float, clock):
        import numpy as np
        from fx.devices import Device
        self.id = "strip"
        self.type = "wled"
        self._timing_buffer = None
        self._timing_delay_s = 0.0
        self._np = np
        self._clock = clock
        self.arrivals: list[int] = []           # frames emitted per arrival
        self.emitted: list[int] = []            # each emitted frame's tag
        self._flush_timed = Device._flush_timed.__get__(self)
        self._release_due = Device._release_due.__get__(self)
        self._release_due_count = Device._release_due_count
        from fx import device_timing
        device_timing.set_clock(clock)
        device_timing.apply_offsets({"strip": int(delay_s * 1000), "anchor": 0})

    def _emit_frame(self, frame):
        self.emitted.append(int(self._np.asarray(frame).flat[0]))
        self.arrivals[-1] += 1

    def arrive(self, tag: int) -> None:
        """One rendered frame reaches the flush layer, tagged with `tag` in
        every pixel so an emit can be traced back to the frame it was."""
        self.arrivals.append(0)
        self._flush_timed(self._np.full((3,), tag, dtype=float))


@pytest.fixture
def strip():
    """A fixture with his porch rail's real derived delay (97 ms: the
    162 ms he authored minus the crystal's anchoring 65)."""
    class _Clock:
        now = 1000.0

        def __call__(self):
            return self.now

        def advance(self, dt):
            self.now += dt
    from fx import device_timing
    clock = _Clock()
    dev = _Flushed(0.097, clock)
    dev.clock = clock
    yield dev
    device_timing.set_clock(None)
    device_timing.clear()


def _render(dev, interval_s: float, frames: int, start_tag: int = 0) -> int:
    tag = start_tag
    for _ in range(frames):
        dev.clock.advance(interval_s)
        dev.arrive(tag)
        tag += 1
    return tag


def test_steady_state_flushes_exactly_one_frame_per_arrival_at_any_rate(strip):
    """The pacing hold. Once the delay is primed, every arrival releases
    exactly one frame — at the room's rate, at a capped rate, and at the
    parked rate — so this behaves as the single emit it always was."""
    for interval in (1 / 49.0, 1 / 20.0, 1 / 10.0, 1 / 2.0):
        strip.arrivals.clear()
        _render(strip, interval, 40)
        settled = strip.arrivals[12:]
        assert settled, interval
        assert set(settled) == {1}, (interval, collections.Counter(settled))


def test_a_frame_rate_drop_never_bursts_the_held_frames(strip):
    """HIS DEFECT. 49 fps -> 10 fps with a 97 ms delay primed: five frames
    come due on the first slow arrival. No arrival may flush more than one
    of them, and the one it flushes is the NEWEST — the frame actually in
    step with now, not the oldest of a stale backlog."""
    tag = _render(strip, 1 / 49.0, 60)
    held = len(strip._timing_buffer)
    assert held >= 4, "the delay is not primed — the measurement is void"
    strip.arrivals.clear()
    strip.emitted.clear()

    first_slow = tag
    _render(strip, 1 / 10.0, 12, start_tag=tag)

    assert max(strip.arrivals) == 1, \
        f"a frame-rate change flushed a burst: {strip.arrivals}"
    # The newest-due rule, measured: the first slow arrival skips straight
    # past the backlog to the freshest frame that is due.
    assert strip.emitted[0] >= first_slow - 1, \
        f"the oldest stale frame was shown, not the newest due one: {strip.emitted[:3]}"
    assert strip.emitted == sorted(strip.emitted), "frames were reordered"


def test_a_frame_rate_rise_never_bursts_either(strip):
    """The way back out of a mode — 10 fps -> 49 — is the same hold."""
    tag = _render(strip, 1 / 10.0, 30)
    strip.arrivals.clear()
    _render(strip, 1 / 49.0, 60, start_tag=tag)
    assert max(strip.arrivals) == 1, f"the way out flushed a burst: {strip.arrivals}"


def test_the_measurement_would_go_red_on_the_old_release_rule(strip):
    """The instrument proves it can fail: the old rule ("release every due
    frame on this arrival") really does burst on the same input, so the
    test above is measuring the fix and not a tautology."""
    import numpy as np
    _render(strip, 1 / 49.0, 60)
    buffer = strip._timing_buffer
    now = strip.clock.now + 1 / 10.0
    buffer.append((now + 0.097, np.full((3,), 99, dtype=float)))
    due = 0
    while due < len(buffer) and buffer[due][0] <= now:
        due += 1
    assert due > 1, ("the old rule released only one frame here — the "
                     "burst this test exists for cannot be reproduced")


def test_the_queue_is_still_bounded_however_long_it_is_held(strip):
    """device_timing's overflow rule survives the collapse: a delay that
    nothing drains may never grow an unbounded queue of pixel arrays."""
    from fx import device_timing
    for _ in range(device_timing.MAX_BUFFERED_FRAMES + 50):
        strip.arrive(0)                         # the clock never advances
    assert len(strip._timing_buffer) <= device_timing.MAX_BUFFERED_FRAMES


def test_a_changed_delay_drains_as_one_frame_and_keeps_its_order(strip):
    """Editing an offset still drains what is held before the new delay
    applies (frames can never be reordered by an edit) — as one frame, for
    the same reason a rate change is."""
    from fx import device_timing
    _render(strip, 1 / 49.0, 60)
    assert strip._timing_buffer
    strip.arrivals.clear()
    device_timing.apply_offsets({"strip": 400, "anchor": 0})
    strip.clock.advance(1 / 49.0)
    strip.arrive(777)
    assert strip.arrivals == [1], f"the edit flushed a burst: {strip.arrivals}"
