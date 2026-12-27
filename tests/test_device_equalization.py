"""PER-DEVICE MEASUREMENT -> PROPOSED EQUALIZATION.

His belief that the Hue lights are slower than the WLEDs is a HYPOTHESIS
this mode measures, not a fact encoded anywhere: nothing in the arithmetic
knows a device's type, and the ordering falls out of the numbers.

What is proven here:
  * the pattern can be narrowed to ONE device, and a narrowed run leaves
    every other virtual completely alone — not snapshotted, not written,
    not reverted, still playing the show;
  * a run records WHICH device it measured, so the log can be grouped;
  * the proposal takes the SLOWEST device as the reference, so every
    proposed offset is a WAIT (>= 0, his convention: positive = later) and
    nothing is ever asked to fire before the renderer drew it;
  * the offsets already in force are subtracted back out, so re-measuring
    after applying does not count the correction twice;
  * **a run carries the delay IT was taken under, so the proposal holds
    still across a press** — pressing Apply any number of times with no new
    measurement in between leaves every proposed offset identical, and runs
    taken under DIFFERENT delays still combine correctly (2026-12-27: his
    own report that "AV Sync proposes a different light delay after each
    Apply", and Evening 2 compares the two systems on this page);
  * records written before that stamp existed are handled by a stated,
    conservative rule rather than a guess, and nothing rewrites them;
  * it NEVER writes — applying is his press, per device.
"""
from __future__ import annotations

import asyncio

import pytest

from spectra.services import device_equalization as eq
from spectra.services.av_sync_pattern import PatternDriver


def _rec(device_id, offset, ok=True, sigma=8.0, at="2026-08-28T20:00:00+0000",
         delay=None):
    """One stored run. `delay` is the stamp av_sync_session writes — the
    delay that device's frames were being held for while the run was taken.
    Left out entirely (not set to None) when the caller wants a LEGACY
    record, because a record written before the stamp existed has no such
    key at all; `delay=0` is a real stamp meaning nothing was held."""
    record = {"ok": ok, "device_id": device_id, "av_offset_ms": offset,
              "sigma_ms": sigma, "at_iso": at, "mode": "pattern"}
    if delay is not None:
        record["applied_delay_ms"] = delay
    return record


# ── the proposal ────────────────────────────────────────────────────────────

def test_one_device_alone_says_nothing_and_refuses_by_name():
    prop = eq.proposal([_rec("hue", 120.0)])
    assert not prop.applicable
    assert "at least two devices" in prop.reason
    assert prop.proposals == []


def test_the_slowest_device_is_the_reference_and_every_proposal_is_a_wait():
    """A fixture can only be made to WAIT. The device whose light arrives
    LATEST sets the pace at 0; each faster device is asked to hold back the
    difference — so no proposal is ever negative, because a negative one
    would be asking a light to fire before its frame was drawn."""
    prop = eq.proposal([_rec("hue", 120.0), _rec("wled", 40.0), _rec("strip", 95.0)])
    assert prop.applicable
    assert prop.reference_device_id == "hue"
    by_id = {p["device_id"]: p for p in prop.proposals}
    assert by_id["hue"]["proposed_timing_offset_ms"] == 0
    assert by_id["strip"]["proposed_timing_offset_ms"] == 25
    assert by_id["wled"]["proposed_timing_offset_ms"] == 80
    assert all(p["proposed_timing_offset_ms"] >= 0 for p in prop.proposals)
    assert prop.spread_ms == pytest.approx(80.0)


def test_the_type_of_a_device_never_enters_the_arithmetic():
    """His Hue-slower-than-WLED belief is measured, not assumed: the same
    numbers with the names swapped produce the mirrored answer."""
    a = eq.proposal([_rec("hue", 120.0), _rec("wled", 40.0)])
    b = eq.proposal([_rec("hue", 40.0), _rec("wled", 120.0)])
    assert a.reference_device_id == "hue"
    assert b.reference_device_id == "wled"


def test_the_offsets_already_applied_are_subtracted_back_out():
    """The flash pattern's writes leave through the SAME delayed device
    flush as everything else, so a device already held back 80 ms measures
    80 ms later. Counting that again would make every re-measure chase its
    own tail — after applying an equalization, re-measuring must propose
    keeping it, not doubling it."""
    # after applying the equalization above, wled is held 80 ms and now
    # measures level with hue
    prop = eq.proposal([_rec("hue", 120.0), _rec("wled", 120.0)],
                       offsets={"hue": 0, "wled": 80})
    by_id = {p["device_id"]: p for p in prop.proposals}
    assert by_id["wled"]["proposed_timing_offset_ms"] == 80
    assert by_id["wled"]["delta_ms"] == 0, "a settled room proposes no change"
    assert by_id["hue"]["proposed_timing_offset_ms"] == 0


def test_the_delay_is_taken_from_the_offsets_the_way_the_engine_takes_it():
    """`applied_delay = offset - min(offset)` — the same translation
    fx/device_timing.py makes, so an all-negative or all-positive authored
    set is read exactly as the lights see it."""
    assert eq.applied_delays_ms({"a": -100, "b": 0, "c": 150}) == {"a": 0, "b": 100, "c": 250}
    assert eq.applied_delays_ms({"a": 200, "b": 300}) == {"a": 0, "b": 100}
    assert eq.applied_delays_ms({}) == {}


def test_a_refused_run_contributes_nothing_rather_than_a_guess():
    prop = eq.proposal([_rec("hue", 120.0), _rec("wled", 40.0),
                        _rec("wled", 999.0, ok=False)])
    by_id = {p["device_id"]: p for p in prop.proposals}
    assert by_id["wled"]["measured_av_offset_ms"] == 40.0


def test_repeat_runs_collapse_to_a_median_and_report_their_own_spread():
    prop = eq.proposal([_rec("wled", 40.0), _rec("wled", 44.0), _rec("wled", 120.0),
                        _rec("hue", 200.0)])
    wled = next(m for m in prop.measured if m.device_id == "wled")
    assert wled.av_offset_ms == 44.0          # median, not the outlier
    assert wled.runs == 3
    assert wled.spread_ms == pytest.approx(80.0)


def test_a_proposal_past_the_clamp_is_named_not_silently_applied():
    prop = eq.proposal([_rec("slow", 1500.0), _rec("fast", 0.0)])
    by_id = {p["device_id"]: p for p in prop.proposals}
    assert by_id["fast"]["proposed_timing_offset_ms"] == 1000
    assert prop.out_of_range == ["fast"]


def test_every_result_says_the_global_shift_is_the_rooms_own_loop():
    """After equalizing, the room as a whole lands later by the spread —
    absorbed by the EXISTING re-measure + apply loop, not by anything
    here. That sentence ships with every result."""
    for prop in (eq.proposal([_rec("a", 1.0)]),
                 eq.proposal([_rec("a", 1.0), _rec("b", 2.0)])):
        assert "re-measure" in prop.after_note
        assert "A/V sync lead" in prop.after_note


def test_the_proposal_never_writes_anything():
    from spectra.services import device_settings
    eq.proposal([_rec("hue", 120.0), _rec("wled", 40.0)])
    assert device_settings.load_all() == {}


def test_each_row_carries_a_sentence_a_human_can_read():
    prop = eq.proposal([_rec("hue", 120.0), _rec("wled", 40.0)])
    by_id = {p["device_id"]: p for p in prop.proposals}
    assert "slowest" in by_id["hue"]["sentence"]
    assert "waits 80 ms" in by_id["wled"]["sentence"]


# ── the proposal holds still across a press ─────────────────────────────────

def test_pressing_apply_again_and_again_proposes_the_very_same_thing():
    """HIS REPORT, 2026-12-27: "AV Sync proposes a different light delay
    after each Apply". The cause was subtracting TODAY's delay from every
    stored run, so the press itself changed how the same runs read. With
    each run carrying its own delay, applying an offset cannot reinterpret a
    measurement taken before it — so the proposal is a fixed point of the
    press, which is what Evening 2's comparison needs."""
    records = [_rec("hue", 120.0, delay=0), _rec("wled", 40.0, delay=0)]
    offsets = {"hue": 0, "wled": 0}

    proposed = []
    for _ in range(5):
        prop = eq.proposal(records, offsets)
        by_id = {p["device_id"]: p for p in prop.proposals}
        proposed.append({d: p["proposed_timing_offset_ms"] for d, p in by_id.items()})
        # the press: each device's offset becomes what was proposed
        offsets = {d: p["proposed_timing_offset_ms"] for d, p in by_id.items()}

    assert proposed[0] == {"hue": 0, "wled": 80}
    assert all(p == proposed[0] for p in proposed), \
        f"the proposal moved under repeated presses: {proposed}"
    # and the second press onwards has nothing left to do
    final = eq.proposal(records, offsets)
    assert all(p["delta_ms"] == 0 for p in final.proposals)


def test_the_old_way_really_did_move_under_a_press():
    """A negative control for the test above: the same records read the OLD
    way (today's delay subtracted from runs that never recorded one) do
    drift, so the test above is proving the fix rather than a tautology."""
    legacy = [_rec("hue", 120.0), _rec("wled", 40.0)]      # no stamp at all
    first = eq.proposal(legacy, {"hue": 0, "wled": 0})
    applied = {p["device_id"]: p["proposed_timing_offset_ms"] for p in first.proposals}
    second = eq.proposal(legacy, applied)
    assert applied == {"hue": 0, "wled": 80}
    assert {p["device_id"]: p["proposed_timing_offset_ms"] for p in second.proposals} \
        == {"hue": 0, "wled": 160}, \
        "the legacy reading doubles the correction every press — that is the bug"


def test_runs_taken_under_different_delays_combine_correctly():
    """The median must be taken over the runs' INTRINSIC values, not over
    their raw ones: three runs of the same fixture at three different
    offsets describe ONE fixture, and each has to be brought back to what
    the hardware itself did before any delay was added."""
    records = [
        _rec("wled", 40.0, delay=0),       # intrinsic 40
        _rec("wled", 140.0, delay=100),    # intrinsic 40
        _rec("wled", 90.0, delay=50),      # intrinsic 40
        _rec("hue", 120.0, delay=0),
    ]
    prop = eq.proposal(records, {"hue": 0, "wled": 50})
    wled = next(m for m in prop.measured if m.device_id == "wled")
    assert wled.intrinsic_ms == pytest.approx(40.0)
    by_id = {p["device_id"]: p for p in prop.proposals}
    assert by_id["wled"]["proposed_timing_offset_ms"] == 80
    # the raw median would have been 90, i.e. a 30 ms proposal — wrong
    assert wled.av_offset_ms == pytest.approx(90.0)


def test_a_runs_delay_is_the_one_it_recorded_not_todays():
    """Same stored run, two different offsets authored today: the intrinsic
    arrival is unchanged, because the run's own stamp is what counts."""
    records = [_rec("hue", 120.0, delay=0), _rec("wled", 140.0, delay=100)]
    a = eq.proposal(records, {"hue": 0, "wled": 100})
    b = eq.proposal(records, {"hue": 0, "wled": 900})
    assert ([p["proposed_timing_offset_ms"] for p in a.proposals]
            == [p["proposed_timing_offset_ms"] for p in b.proposals])


def test_a_zero_stamp_is_a_real_measurement_not_a_missing_one():
    """`applied_delay_ms: 0` means the fixture was held for nothing — a
    measurement, not an absent key. Reading it as absent would send the
    device down the legacy path and subtract today's delay as well."""
    records = [_rec("hue", 120.0, delay=0), _rec("wled", 40.0, delay=0)]
    prop = eq.proposal(records, {"hue": 0, "wled": 500})
    wled = next(m for m in prop.measured if m.device_id == "wled")
    assert wled.delay_source == "recorded"
    assert wled.intrinsic_ms == pytest.approx(40.0)


# ── records written before the stamp existed ────────────────────────────────

def test_a_device_with_any_stamped_run_ignores_its_unstamped_ones():
    """A run whose delay nobody recorded cannot be made comparable to one
    whose delay is known, so it is EXCLUDED rather than guessed at — and the
    result says how many were dropped instead of quietly shrinking."""
    records = [_rec("wled", 999.0), _rec("wled", 888.0),        # legacy, dropped
               _rec("wled", 40.0, delay=0),
               _rec("hue", 120.0, delay=0)]
    prop = eq.proposal(records, {"hue": 0, "wled": 0})
    wled = next(m for m in prop.measured if m.device_id == "wled")
    assert wled.runs == 1
    assert wled.ignored_runs == 2
    assert wled.delay_source == "recorded"
    assert wled.intrinsic_ms == pytest.approx(40.0)


def test_ignored_runs_counts_every_legacy_run_outside_a_narrow_window():
    """`stamped` can be much narrower than RUNS_PER_DEVICE, which makes the
    window `per_device_measurements` actually draws from (`newest`) reach
    further back into history than a fixed-size slice of the raw log would
    — exactly the shape every device with pre-existing history hits on its
    first post-deploy remeasurement: seven legacy runs, then one new
    stamped one. All seven were excluded from the median, and the count
    must say so, not just the four that fall in the last five raw runs."""
    records = ([_rec("wled", 900.0 + i) for i in range(7)]       # legacy
               + [_rec("wled", 40.0, delay=0)]                   # stamped
               + [_rec("hue", 120.0, delay=0)])
    prop = eq.proposal(records, {"hue": 0, "wled": 0})
    wled = next(m for m in prop.measured if m.device_id == "wled")
    assert wled.runs == 1
    assert wled.ignored_runs == 7
    assert wled.intrinsic_ms == pytest.approx(40.0)


def test_a_device_with_only_legacy_runs_falls_back_to_todays_delay():
    """No stamped run at all -> exactly the behaviour this device had
    before, no better and no worse, and the result SAYS so."""
    records = [_rec("hue", 120.0), _rec("wled", 120.0)]
    prop = eq.proposal(records, offsets={"hue": 0, "wled": 80})
    by_device = {m.device_id: m for m in prop.measured}
    assert by_device["wled"].delay_source == "current"
    assert by_device["wled"].applied_delay_ms == 80
    assert by_device["wled"].intrinsic_ms == pytest.approx(40.0)
    assert by_device["wled"].ignored_runs == 0


def test_the_fallback_is_per_device_not_per_log():
    """One device's missing stamp must not drag a stamped device back onto
    today's delay — the two are measured independently and are read
    independently."""
    records = [_rec("hue", 120.0),                       # legacy
               _rec("wled", 140.0, delay=100)]           # stamped
    prop = eq.proposal(records, {"hue": 0, "wled": 100})
    by_device = {m.device_id: m for m in prop.measured}
    assert by_device["hue"].delay_source == "current"
    assert by_device["wled"].delay_source == "recorded"
    assert by_device["wled"].intrinsic_ms == pytest.approx(40.0)


def test_nothing_here_rewrites_a_stored_measurement():
    """The legacy rule is applied at READ time: the records handed in come
    back untouched, so a stored measurement file is never edited to invent a
    delay it never recorded."""
    records = [_rec("hue", 120.0), _rec("wled", 40.0, delay=0)]
    before = [dict(r) for r in records]
    eq.proposal(records, {"hue": 0, "wled": 0})
    assert records == before


def test_an_unreadable_stamp_is_read_as_no_stamp():
    """A record whose delay is a string or a null is not trusted as a
    number — it goes down the stated legacy path rather than crashing the
    page or silently subtracting 0."""
    assert eq.recorded_delay_ms({"applied_delay_ms": None}) is None
    assert eq.recorded_delay_ms({"applied_delay_ms": "later"}) is None
    assert eq.recorded_delay_ms({}) is None
    assert eq.recorded_delay_ms({"applied_delay_ms": 0}) == 0
    assert eq.recorded_delay_ms({"applied_delay_ms": 80.4}) == 80


# ── the stamp is written at measurement time ────────────────────────────────

def test_a_run_records_the_delay_that_was_in_the_light_path(tmp_path):
    """The session reads the delay off the render plane as the run STARTS
    and keeps it on the record — that stamp is the whole mechanism behind
    the idempotence above."""
    from spectra.services import av_sync_session as ses

    class _Pattern:
        active = False

        async def start(self, **kw):
            from spectra.services.av_sync_pattern import PatternRun
            return PatternRun(seed=1, started_at=0.0, duration_s=1.0,
                              virtual_ids=["hue-lights"],
                              device_id=kw.get("device_id"))

    async def send(_m):
        return None

    async def go(tmp):
        session = ses.Session(send, pattern=_Pattern(), audio_ref=_NullAudioRef(),
                              measurements_file=tmp,
                              applied_delay_ms=lambda did: {"hue-bridge-1": 120}[did])
        await session.handle({"type": "measure", "mode": "pattern",
                              "device_id": "hue-bridge-1"})
        return session

    tmp = tmp_path / "m.json"
    session = asyncio.run(go(tmp))
    assert session.applied_delay_ms == 120
    record = session._record(_ok_estimate(), final=True)
    assert record["applied_delay_ms"] == 120
    assert ses.load_measurements(tmp)[-1]["applied_delay_ms"] == 120


def test_a_whole_room_run_stamps_no_delay_because_it_measures_no_one_device():
    from spectra.services import av_sync_session as ses

    async def send(_m):
        return None

    session = ses.Session(send, audio_ref=_NullAudioRef(),
                          applied_delay_ms=lambda did: 500)
    assert session._read_applied_delay(None) is None


def test_a_delay_reader_that_raises_is_unknown_not_zero():
    """An invented 0 would be subtracted as truth. Unknown is recorded as
    unknown, which sends that run down the stated legacy path."""
    from spectra.services import av_sync_session as ses

    def boom(_did):
        raise RuntimeError("render plane down")

    async def send(_m):
        return None

    session = ses.Session(send, audio_ref=_NullAudioRef(), applied_delay_ms=boom)
    assert session._read_applied_delay("hue-bridge-1") is None


def test_the_live_reader_reads_the_render_plane_itself():
    """Not a re-derivation from the stored offsets: `fx.device_timing` is
    where the device flush layer reads the delay, so it is the one place
    that knows what the light path actually did."""
    from fx import device_timing
    from spectra.services import av_sync_session as ses
    try:
        device_timing.apply_offsets({"hue": 100, "wled": 0})
        assert ses.live_applied_delay_ms("hue") == 100
        assert ses.live_applied_delay_ms("wled") == 0
        assert ses.live_applied_delay_ms("unknown-device") == 0
    finally:
        device_timing.clear()


def _ok_estimate():
    """The smallest Estimate the record builder accepts — this test cares
    only about the delay stamp travelling with it."""
    from spectra.services import av_sync_correlate as corr
    from spectra.services.av_sync_session import Estimate
    lag = corr.LagEstimate(True, 0.0, 0.01, 1.0, 0.1, 0.5, 10, 10)
    return Estimate(ok=True, av_offset_ms=40.0, sigma_ms=8.0, light=lag, audio=lag,
                    light_region="mean", light_ref={"kind": "pattern"},
                    clock={}, statement="ok", reason="",
                    systematics=[], systematic_bound_ms=0.0,
                    systematic_later_ms=0.0, systematic_earlier_ms=0.0,
                    window_s=12.0)


# ── the pattern's per-device targeting ──────────────────────────────────────

def _driver(virtuals):
    written: list[list[dict]] = []

    async def get_virtuals():
        return virtuals

    async def apply_writes(writes, *, transition_ms=0):
        written.append(list(writes))

    async def sleep(_s):
        return None

    driver = PatternDriver(get_virtuals=get_virtuals, apply_writes=apply_writes,
                           clock=lambda: 100.0, sleep=sleep)
    return driver, written


async def _drive(driver, *, seed, device_id=None):
    """Start a run and let it finish. The driver's sleep is faked to return
    immediately, so the whole schedule (type switch, every edge, the
    revert) runs as soon as the drive task gets control."""
    done = asyncio.Event()
    run = await driver.start(duration_s=1.0, seed=seed, device_id=device_id,
                             on_done=lambda _r: done.set())
    await asyncio.wait_for(done.wait(), 5.0)
    return run


ROOM = {
    "crystal": {"active": True, "effect": {"type": "blackhole", "config": {"spin": 0.5}}},
    "hue-lights": {"active": True, "effect": {"type": "power", "config": {"brightness": 1.0}}},
    "tv-mapper": {"active": True, "effect": {"type": "melt", "config": {}}},
}


def test_a_narrowed_run_flashes_only_that_devices_virtuals(monkeypatch):
    driver, written = _driver(ROOM)

    async def fake_virtuals_for_device(device_id):
        return {"hue-bridge-1": ["hue-lights"]}.get(device_id, [])

    import spectra.services.av_sync_pattern as pat
    monkeypatch.setattr(pat, "virtuals_for_device", fake_virtuals_for_device)

    run = asyncio.run(_drive(driver, seed=7, device_id="hue-bridge-1"))
    assert run.virtual_ids == ["hue-lights"]
    assert run.device_id == "hue-bridge-1"
    touched = {w["virtual_id"] for batch in written for w in batch}
    assert touched == {"hue-lights"}, \
        "a per-device run must leave every other virtual playing the show"


def test_an_unnarrowed_run_still_flashes_the_whole_room():
    driver, written = _driver(ROOM)

    run = asyncio.run(_drive(driver, seed=7))
    assert run.virtual_ids == ["crystal", "hue-lights", "tv-mapper"]
    assert run.device_id is None


def test_a_device_with_no_virtual_is_a_named_refusal_not_a_silent_no_op(monkeypatch):
    driver, written = _driver(ROOM)

    async def none_for_device(_device_id):
        return []

    import spectra.services.av_sync_pattern as pat
    monkeypatch.setattr(pat, "virtuals_for_device", none_for_device)

    async def go():
        await driver.start(duration_s=1.0, device_id="ghost")

    with pytest.raises(RuntimeError, match="no virtual rendering onto it"):
        asyncio.run(go())
    assert written == [], "a refused run must never write to the room"
    assert not driver.active


def test_a_narrowed_run_reverts_only_what_it_touched(monkeypatch):
    driver, written = _driver(ROOM)

    async def one(_device_id):
        return ["hue-lights"]

    import spectra.services.av_sync_pattern as pat
    monkeypatch.setattr(pat, "virtuals_for_device", one)

    asyncio.run(_drive(driver, seed=3, device_id="hue-bridge-1"))
    revert = written[-1]
    assert [w["virtual_id"] for w in revert] == ["hue-lights"]
    assert revert[0]["effect_type"] == "power"
    assert revert[0]["config"] == {"brightness": 1.0}


def test_the_run_record_carries_the_device_so_the_log_can_be_grouped():
    driver, _ = _driver(ROOM)

    assert asyncio.run(_drive(driver, seed=1)).as_dict()["device_id"] is None


# ── the wire ────────────────────────────────────────────────────────────────

def test_the_measure_message_carries_a_device_id_to_the_pattern(monkeypatch):
    """The phone's `measure` message accepts `device_id`, and it reaches
    the pattern driver — the per-device mode is not a separate code path,
    it is the same measurement narrowed."""
    from spectra.services import av_sync_session as ses

    seen = {}

    class _Pattern:
        active = False

        async def start(self, **kw):
            seen.update(kw)
            from spectra.services.av_sync_pattern import PatternRun
            return PatternRun(seed=1, started_at=0.0, duration_s=1.0,
                              virtual_ids=["hue-lights"],
                              device_id=kw.get("device_id"))

    sent: list[dict] = []

    async def send(m):
        sent.append(m)

    async def go():
        session = ses.Session(send, pattern=_Pattern(),
                              audio_ref=_NullAudioRef())
        await session.handle({"type": "measure", "mode": "pattern",
                              "duration_s": 4, "device_id": "hue-bridge-1"})
        return session

    session = asyncio.run(go())
    assert seen["device_id"] == "hue-bridge-1"
    assert session.device_id == "hue-bridge-1"
    assert any(m.get("type") == "measure_started" and m.get("device_id") == "hue-bridge-1"
               for m in sent)


def test_a_per_device_run_in_passive_mode_is_refused_by_name():
    """Passive mode watches the whole show; it cannot isolate one device,
    and saying so is better than quietly measuring the room instead."""
    from spectra.services import av_sync_session as ses

    sent: list[dict] = []

    async def send(m):
        sent.append(m)

    async def go():
        session = ses.Session(send, pattern=None, audio_ref=_NullAudioRef())
        await session.handle({"type": "measure", "mode": "show",
                              "device_id": "hue-bridge-1"})

    asyncio.run(go())
    assert sent and sent[-1]["type"] == "error"
    assert "flash pattern" in sent[-1]["message"]


class _NullAudioRef:
    def start(self):
        return True

    def available(self):
        return False

    def stats(self):
        return {}

    def stop(self):
        pass


# ── through the real API, the way his press goes ────────────────────────────

def test_pressing_apply_through_the_api_leaves_the_next_proposal_unchanged(
        tmp_path, monkeypatch):
    """END TO END, the way Evening 2 will read it: GET the proposal, PUT the
    offset it proposed (exactly what the panel's Apply button does), GET it
    again. The proposed numbers must be identical — only `delta_ms` falls to
    0, which is the press landing rather than the proposal moving."""
    import json

    from fastapi.testclient import TestClient

    from spectra import config as scfg
    from spectra.app import create_app

    path = tmp_path / "m.json"
    path.write_text(json.dumps({"measurements": [
        _rec("hue-bridge-1", 120.0, delay=0),
        _rec("wled-strip", 40.0, delay=0),
    ]}), encoding="utf-8")
    monkeypatch.setattr(scfg, "AV_SYNC_MEASUREMENTS_FILE", path)

    with TestClient(create_app()) as client:
        def read():
            body = client.get("/api/av-sync/device-proposal").json()
            assert body["applicable"], body.get("reason")
            return {p["device_id"]: p for p in body["proposals"]}

        before = read()
        assert before["wled-strip"]["proposed_timing_offset_ms"] == 80
        assert before["wled-strip"]["delta_ms"] == 80

        for row in before.values():                 # his press, per device
            r = client.put(f"/api/devices/{row['device_id']}/timing",
                           json={"timing_offset_ms": row["proposed_timing_offset_ms"]})
            assert r.status_code == 200, r.text

        after = read()
        assert ({d: p["proposed_timing_offset_ms"] for d, p in after.items()}
                == {d: p["proposed_timing_offset_ms"] for d, p in before.items()})
        assert all(p["delta_ms"] == 0 for p in after.values())
        # and a second press changes nothing at all
        for row in after.values():
            client.put(f"/api/devices/{row['device_id']}/timing",
                       json={"timing_offset_ms": row["proposed_timing_offset_ms"]})
        third = read()
        assert ({d: p["proposed_timing_offset_ms"] for d, p in third.items()}
                == {d: p["proposed_timing_offset_ms"] for d, p in before.items()})
