"""THE LEVER-IS-REAL SELF-TEST, PROVEN IN BOTH DIRECTIONS.

A gate that refuses everything is a wall, not an instrument, so every
property here is proven twice: the RED case must refuse and the GREEN case
must PASS AND LET WORK THROUGH.

  RED     tonight's own measured shape — commanded 10 ms / 60 ms / 200 ms
          producing flat noise-level light (the browser path's real numbers:
          weights 0.0, 0.0014 and 0.0051, while the camera's own converged
          regime wandered 0.23 -> 0.01 between two runs of the same thing).
  GREEN   a camera whose measured light rises with commanded time. It
          passes, and the map that follows it runs.
  DRIFT   a camera whose sensitivity moves between two IDENTICAL commanded
          settings — the invisible re-clamping his own eyes reported as "I
          can see well, then it gets really dark".

The fake camera renders a real greyscale patch whose brightness is a
function of the COMMANDED integration time, so the whole judgement runs
through the production code: the map's own `_map_one`, the real footprint
arithmetic, the real refusal wording. Nothing here touches a room, a light
or a webcam.
"""
from __future__ import annotations

import asyncio

import numpy as np
import pytest

from spectra.models.room_map import AxisCalibration, Point, RoomMap
from spectra.services import capture_runs, lever_selftest, light_field
from spectra.services import capture_settings as cs
from spectra.services import mapping_refusals, room_mapping

AXIS = AxisCalibration(kind="vertical", floor=Point(x=0.5, y=1.0),
                       ceiling=Point(x=0.5, y=0.0))

#: The lit patch, in grid cells. 8x8 cells at byte value V weighs
#: 64 * V / 255, so a byte of 40 already weighs 10 — comfortably clear of
#: `light_field.UNSEEN_WEIGHT`, and a byte of 0.05 weighs 0.013, which is
#: tonight's shape.
PATCH = 8


class _Camera:
    """A CAMERA MADE OF A RESPONSE CURVE. `respond` turns the commanded
    integration time into a camera byte; that is the ONLY thing separating
    an honest camera from tonight's."""

    def __init__(self, respond):
        self.respond = respond
        self.captures = 0

    def frame(self, exposure, lit: bool) -> np.ndarray:
        grid = np.zeros((36, 64), dtype=np.float64)
        if lit:
            value = float(self.respond(exposure, self.captures))
            grid[10:10 + PATCH, 20:20 + PATCH] = value
        return grid


class _Session(cs.SessionCameraDouble):
    """A connected, locked, NATIVE camera session."""
    pose_id = "pose-lever"
    id = "sess-lever"
    run_abort = None
    keep_full_frames = False
    lever_verdict = None

    class lock:
        exposure_locked = True
        white_balance_locked = True
        exposure_mode = "manual"
        white_balance_mode = "manual"
        locked = True

        @staticmethod
        def as_dict():
            return {"exposure_locked": True, "white_balance_locked": True,
                    "exposure_time": None, "gain": None,
                    "exposure_time_range": [3.0, 2047.0],
                    # HIS OWN KIOSK BRIO'S SHAPE (2026-09-09): a 30 fps
                    # sensor with the dynamic-framerate control present and
                    # ON. That makes the SHORT-EXPOSURE REGIME real in every
                    # run below rather than modelled — the double inherits
                    # the production negotiation, so a camera that reports
                    # these is a camera the ceiling actually applies to.
                    "sensor_fps": 30.0,
                    "dynamic_framerate": 1,
                    "manual_refusals": []}

    def __init__(self, camera: _Camera, *, native=True):
        self.camera = camera
        self.camera_configs = []
        self.dark_next = True
        self.hello = {"client": lever_selftest.NATIVE_CLIENT,
                      "host": "capture-pi"} if native else {
            "user_agent": "Mozilla/5.0 (iPhone)"}
        self.camera_lock = dict(self.lock.as_dict())

    def refusal(self):
        return None

    def _camera_clock(self):
        return 0.0

    def _camera_lock_view(self):
        """A DRIVER THAT TAKES EVERY SETTING — which is tonight's whole
        point. The read-back always agrees with the request; only the
        measured light can tell an honest camera from a dead lever.

        THE SWITCH ECHOES TOO, for the same reason: a driver that took the
        write reports the value back, and only what the LIGHT does can
        separate that from a sensor ignoring it."""
        out = {**self.camera_lock,
               "exposure_time": self.camera_request.exposure_time,
               "gain": self.camera_request.gain}
        if self.camera_request.dynamic_framerate is not None:
            out["dynamic_framerate"] = self.camera_request.dynamic_framerate
        return out

    async def gather(self, seconds, min_frames=1):
        exposure = self.camera_request.exposure_time
        lit = not self.dark_next
        self.dark_next = not self.dark_next
        if lit:
            self.camera.captures += 1
        grid = self.camera.frame(exposure, lit)
        return [grid, grid], [10, 10]


def _virtual(device):
    return {"active": True, "pixel_count": 20, "config": {"grouping": 1},
            "segments": [[device, 0, 19, False]],
            "effect": {"type": "singleColor", "config": {}}}


def _deps(session, **kw):
    async def get_virtuals():
        return {"strip": _virtual("strip-fixture")}

    async def chains():
        return {"strip": [{"id": "strip-fixture", "type": "wled"}]}

    async def open_hold(*a, **k):
        return {"held": True}

    async def close_hold():
        return None

    async def sleep(_s):
        return None

    kw.setdefault("open_hold", open_hold)
    return room_mapping.RunDeps(
        session=session, get_virtuals=get_virtuals, carrier_devices=chains,
        close_hold=close_hold, sleep=sleep, clock=lambda: 0.0,
        spectra_owns=lambda: True, **kw)


def _room():
    return RoomMap(name="Living room", carrier_ids=["strip"], axis=AXIS)


# ── the response curves ────────────────────────────────────────────────────

#: What a camera that was asked for nothing settles on, so an ordinary map
#: after a self-test still sees light. `n` is the lit capture's own number.
CONVERGED = 200


def honest(exposure, _n):
    """A sensor in its linear regime: more time, more light."""
    return 0.2 * float(exposure or CONVERGED)


def tonight(exposure, _n):
    """HIS OWN MEASURED SHAPE. The three commanded times produced weights of
    0.0, 0.0014 and 0.0051 — proportional to two significant figures and
    every one of them at the noise floor, which is exactly why the SIGNAL
    check has to come before the RESPONSE check."""
    return 0.0002 * float(exposure or CONVERGED)


def wanders(exposure, n):
    """The re-clamping camera: it obeys, and then its sensitivity moves
    under a command that did not. 0.23 -> 0.01 is the pair he actually saw,
    which is the twenty-three here."""
    return honest(exposure, n) / (23.0 if n >= 3 else 1.0)


# ── 1. THE JUDGEMENT, as a pure function ───────────────────────────────────

def _readings(weights, saturated=0.0):
    return [lever_selftest.Reading(label=label, exposure_time=e, ok=True,
                                   weight=w, saturated_fraction=saturated)
            for label, e, w in zip(("dim", "bright", "repeat"),
                                   (50, 200, 200), weights)]


def test_red_tonights_flat_noise_refuses():
    verdict, response, _repeat, _notes = lever_selftest.judge(
        _readings([0.0, 0.0014, 0.0051]))
    assert verdict == mapping_refusals.LEVER_NO_SIGNAL
    assert verdict in mapping_refusals.LEVER_REFUSING
    assert response is None, ("no ratio is quoted between two noise "
                              "readings — it would look like a response")


def test_red_a_dead_lever_with_real_light_refuses_as_no_response():
    verdict, response, _r, _n = lever_selftest.judge(
        _readings([40.0, 41.0, 41.0]))
    assert verdict == mapping_refusals.LEVER_NO_RESPONSE
    assert response == pytest.approx(1.025, abs=1e-3)


def test_green_a_connected_lever_passes():
    verdict, response, repeat, _n = lever_selftest.judge(
        _readings([10.0, 40.0, 39.0]))
    assert verdict == mapping_refusals.LEVER_OK
    assert verdict not in mapping_refusals.LEVER_REFUSING
    assert response == pytest.approx(4.0)
    assert repeat == pytest.approx(0.975)


def test_green_light_appearing_where_there_was_none_is_a_response():
    """A dim regime under the floor has no honest denominator, but going
    from nothing to a real reading is still a response."""
    verdict, response, _r, notes = lever_selftest.judge(
        _readings([0.2, 40.0, 41.0]))
    assert verdict == mapping_refusals.LEVER_OK
    assert response is None
    assert any("appeared where there was none" in n for n in notes)


def test_drift_between_two_identical_commands_refuses():
    verdict, _response, repeat, _n = lever_selftest.judge(
        _readings([10.0, 40.0, 40.0 / 23.0]))
    assert verdict == mapping_refusals.LEVER_DRIFT
    assert repeat < 1.0 / lever_selftest.REPEAT_BAND


def test_the_instruments_own_wobble_is_never_drift():
    """The map's own tie band for two readings of one regime is 10%
    (`exposure_test.TIE_FRACTION`). The repeat band is five times looser, so
    ordinary noise cannot fire it."""
    for repeat_weight in (36.0, 44.0):
        verdict, _resp, _rep, _n = lever_selftest.judge(
            _readings([10.0, 40.0, repeat_weight]))
        assert verdict == mapping_refusals.LEVER_OK


def test_a_clipped_bright_regime_is_evidence_not_a_failure():
    """You cannot clip a sensor by leaving its exposure alone. A saturated
    bright regime that measured more than the dim one passes with a note
    rather than failing a ratio bar it can no longer meet."""
    verdict, response, _rep, notes = lever_selftest.judge(
        _readings([30.0, 40.0, 40.0], saturated=0.5))
    assert verdict == mapping_refusals.LEVER_OK
    assert response < lever_selftest.min_response_ratio()
    assert any("clipped" in n for n in notes)


def test_a_capture_that_produced_no_reading_is_unproven_not_broken():
    readings = _readings([10.0, 40.0, 40.0])
    readings[1].ok, readings[1].weight = False, 0.0
    verdict, _r, _rep, _n = lever_selftest.judge(readings)
    assert verdict == mapping_refusals.LEVER_UNPROVEN
    assert verdict not in mapping_refusals.LEVER_REFUSING, \
        "'we could not check' is not 'we checked and it is broken'"


# ── 2. THE WHOLE RUN, on the real capture machinery ────────────────────────

def _run(camera, **kw):
    sess = _Session(camera)
    return sess, asyncio.run(lever_selftest.run_selftest(
        _room(), _deps(sess), **kw))


def test_the_run_refuses_tonights_camera_by_name():
    sess, verdict = _run(_Camera(tonight))
    assert verdict.verdict == mapping_refusals.LEVER_NO_SIGNAL
    assert verdict.refuses and not verdict.proven
    # THE REFUSAL NAMES BOTH COMMANDS AND BOTH MEASUREMENTS. The two
    # commands are whatever the SHORT REGIME allowed on this camera, read
    # off the verdict rather than typed here — pinning them would make this
    # a test about two constants instead of about the refusal.
    dim, bright = (r.exposure_time for r in verdict.readings[:2])
    assert f"integration time of {dim}" in verdict.reason
    assert f"integration time of {bright}" in verdict.reason
    assert "below the 1 an emitter must clear" in verdict.reason
    assert "measure the camera" not in verdict.reason  # it says "mood"
    assert "calibration taken through it would measure nothing" in verdict.reason
    # AND THE THIRD READING IS ADDED, NOT SUBSTITUTED. A capped camera has
    # one more honest explanation for "no light" — not enough light for the
    # time it can hold — and naming it must not delete the two that were
    # already true, or a genuinely dead lever reads as a room problem.
    assert "Check the aim first, then the camera" in verdict.reason
    assert "THIRD reading" in verdict.reason
    assert "floor was not lowered" in verdict.reason


def test_the_run_passes_an_honest_camera_and_says_what_it_measured():
    sess, verdict = _run(_Camera(honest))
    assert verdict.proven, verdict.reason
    assert not verdict.refuses
    dim, bright, repeat = (r.exposure_time for r in verdict.readings)
    # STILL TWO DIFFERENT COMMANDS, STILL ONE OF THEM REPEATED, still a real
    # factor apart. The short regime moved WHERE this is measured; it did
    # not soften WHAT has to be true.
    assert bright == repeat and bright > dim
    assert bright / dim >= lever_selftest.MIN_PROVABLE_FACTOR
    assert verdict.response_ratio == pytest.approx(bright / dim, rel=0.01)
    assert verdict.repeat_ratio == pytest.approx(1.0, rel=0.01)
    assert "reaches its sensor" in verdict.reason
    # AND BOTH COMMANDS SAT INSIDE THE RANGE THIS CAMERA CAN HOLD.
    ceiling = verdict.ceiling
    assert ceiling["units"] == 83 and ceiling["measured_fps"] is True
    assert bright <= ceiling["units"]
    # THE FRAME-RATE CONTROL WAS PINNED OFF FOR EVERY COMMANDED REGIME.
    pins = [c.get("dynamic_framerate") for c in sess.camera_configs
            if c.get("exposure_time") is not None]
    assert pins == [0, 0, 0], pins


def test_the_run_catches_a_camera_that_re_clamps_between_two_identical_asks():
    _sess, verdict = _run(_Camera(wanders))
    assert verdict.verdict == mapping_refusals.LEVER_DRIFT
    assert verdict.refuses
    assert "IDENTICAL" in verdict.reason


def test_the_run_stores_nothing_and_puts_the_camera_back():
    sess = _Session(_Camera(honest))
    saved = []
    deps = _deps(sess, save_room=lambda room: saved.append(room))
    before = cs.CameraRequest(frame_size=cs.MAP_PROFILE)
    asyncio.run(sess.apply_camera(before))
    verdict = asyncio.run(lever_selftest.run_selftest(_room(), deps))
    assert verdict.proven
    assert saved == [], "a self-test never writes a footprint"
    assert sess.camera_request.exposure_time is None, \
        "it left its own bright regime running"


def test_a_camera_whose_range_cannot_span_the_factor_is_unprovable_not_refused():
    sess = _Session(_Camera(honest))
    # A SLOW SENSOR, so the short regime's ceiling (0.25 of a frame
    # interval, 500 units at 5 fps) is nowhere near this camera's own
    # 100..120 and the property under test is the DEVICE's narrow range,
    # exactly as it was before the ceiling existed.
    sess.camera_lock = {**sess.camera_lock, "sensor_fps": 5.0,
                        "exposure_time_range": [100.0, 120.0]}
    verdict = asyncio.run(lever_selftest.run_selftest(_room(), _deps(sess)))
    assert verdict.verdict == mapping_refusals.LEVER_UNPROVABLE
    assert not verdict.refuses, "inventing a fault out of a check we could " \
                                "not make is the one thing this must not do"
    assert "spans less than" in verdict.reason


def test_a_camera_that_refuses_the_tests_own_command_is_unprovable():
    """The self-test needs to COMMAND two integration times. A camera that
    will not take them proves nothing either way — and refusing the run on
    it would be wrong, because the run may not have asked for that lever at
    all (and if it did, its own gate stops it with a better sentence)."""
    sess = _Session(_Camera(honest))
    sess.camera_lock = {**sess.camera_lock,
                        "manual_refusals": ["the driver refused "
                                            "exposure_time_absolute=200"]}
    sess._camera_lock_view = lambda: dict(sess.camera_lock)   # noqa: SLF001
    verdict = asyncio.run(lever_selftest.run_selftest(_room(), _deps(sess)))
    assert verdict.verdict == mapping_refusals.LEVER_UNPROVABLE
    assert not verdict.refuses
    assert "would not take" in verdict.reason


def test_the_bright_regime_is_the_one_the_run_itself_asked_for():
    """Proving the lever at the regime the run is about to use is a stronger
    statement than proving it somewhere else and assuming — SO LONG AS that
    regime is one this camera can hold. 60 is inside the ceiling (83), so it
    is used verbatim and nothing is said about it."""
    _sess, verdict = _run(_Camera(honest), requested_exposure=60)
    assert [r.exposure_time for r in verdict.readings] == [15, 60, 60]
    assert not any("longer than this camera can hold" in n
                   for n in verdict.notes)


def test_a_run_asking_past_the_ceiling_is_shortened_and_says_so():
    """AND WHEN IT IS NOT. His own failing command was 250; the ceiling on a
    30 fps camera is 83. The test still runs — it is a claim about the
    CAMERA, and refusing to make it because the run wanted an untrustworthy
    regime would be the wrong trade — but the verdict SAYS the claim is
    narrower than the run's own ask, because a quietly narrower claim is
    exactly what this instrument exists not to make."""
    _sess, verdict = _run(_Camera(honest), requested_exposure=250)
    assert [r.exposure_time for r in verdict.readings] == [21, 83, 83]
    assert verdict.proven
    said = [n for n in verdict.notes if "longer than this camera can hold" in n]
    assert said and "250" in said[0] and "83" in said[0]


def test_the_ceiling_never_commands_below_what_the_camera_accepts():
    """A camera whose SHORTEST legal exposure is already past its own frame
    interval has no short regime available. The honest answer is
    `unprovable` and a sentence — never a command the driver would refuse,
    which would arrive as a refusal wearing the camera's name for a limit
    that is ours."""
    sess = _Session(_Camera(honest))
    sess.camera_lock = {**sess.camera_lock, "sensor_fps": 30.0,
                        "exposure_time_range": [100.0, 120.0]}
    verdict = asyncio.run(lever_selftest.run_selftest(_room(), _deps(sess)))
    assert verdict.verdict == mapping_refusals.LEVER_UNPROVABLE
    assert not verdict.refuses
    assert verdict.ceiling["units"] == 100, "never under the device minimum"
    assert verdict.ceiling["bound_by"] == "device_min"
    assert "shorter regime is not available" in verdict.reason


# ── 3. THE PREFLIGHT, at the one seam every run passes through ─────────────

def _wire(monkeypatch, sess, room):
    monkeypatch.setattr(capture_runs, "live_session", lambda: sess)
    monkeypatch.setattr(capture_runs.light_field, "get_room",
                        lambda _id: room)
    monkeypatch.setattr(capture_runs.light_field, "put_room",
                        lambda _room: None)
    monkeypatch.setattr(capture_runs.room_mapping, "production_deps",
                        lambda s: _deps(s))


def test_a_refusing_self_test_stops_a_map_before_any_light(monkeypatch):
    sess = _Session(_Camera(tonight))
    room = _room()
    _wire(monkeypatch, sess, room)
    lit = []
    monkeypatch.setattr(capture_runs.room_mapping, "run_mapping",
                        lambda *a, **k: lit.append(1))
    outcome = asyncio.run(capture_runs.run_map(room.id, granularity="whole"))
    assert outcome.status == capture_runs.STATUS_REFUSED
    assert outcome.refusal == "lever"
    assert lit == [], "the map never ran"
    assert outcome.lever["verdict"] == mapping_refusals.LEVER_NO_SIGNAL
    assert "exposure" in outcome.detail
    assert outcome.summary()["lever"]["proven"] is False


def test_a_passing_self_test_lets_the_map_through_and_rides_on_it(monkeypatch):
    """THE GATE THAT OPENS. A self-test that refused everything would be a
    wall — this is the half that proves it is not."""
    sess = _Session(_Camera(honest))
    room = _room()
    _wire(monkeypatch, sess, room)
    outcome = asyncio.run(capture_runs.run_map(room.id, granularity="whole"))
    assert outcome.status == capture_runs.STATUS_OK, outcome.detail
    assert outcome.lever["proven"] is True
    assert outcome.summary()["lever"]["verdict"] == mapping_refusals.LEVER_OK


def test_a_browser_session_is_never_self_tested_and_is_refused_earlier(monkeypatch):
    """THE SELF-TEST NEVER RUNS ON A BROWSER, and since the browser's
    demotion that is because the run is refused BEFORE it, for the broader
    reason: a browser cannot pin the camera at all, so there is nothing here
    to measure.

    THE ORDER MATTERS AND IS ASSERTED. A browser reaching the self-test and
    failing it would say "your camera is not obeying its exposure control",
    which is true of the browser and useless as an instruction — he would go
    and look at the camera. The refusal he gets instead names the client and
    the one next step, and no verdict is left on the session to be read
    later as a finding about that camera."""
    sess = _Session(_Camera(honest), native=False)
    room = _room()
    _wire(monkeypatch, sess, room)
    outcome = asyncio.run(capture_runs.run_map(room.id, granularity="whole"))
    assert outcome.status == capture_runs.STATUS_REFUSED
    assert outcome.refusal == "browser_session", outcome.detail
    # NOT the lever's refusal: this camera was never measured, and the record
    # must not imply it was.
    assert outcome.lever == {}
    assert sess.lever_verdict is None
    view = capture_runs.session_view()
    assert view["native"] is False and view["calibration_grade"] is False
    assert view["source"] == "browser"
    # AND THE SESSION ITSELF IS FINE. Aiming is what it is for.
    assert view["present"] and view["locked"] and view["aiming"] is True
    assert view["refusal"] is None, "the CAMERA lock is not what refused"


def test_the_verdict_is_earned_once_per_session_and_never_inherited(monkeypatch):
    sess = _Session(_Camera(honest))
    room = _room()
    _wire(monkeypatch, sess, room)
    asyncio.run(capture_runs.run_map(room.id, granularity="whole"))
    first = sess.lever_verdict
    assert first is not None and first.proven
    captures = sess.camera.captures
    asyncio.run(capture_runs.run_map(room.id, granularity="whole"))
    assert sess.lever_verdict is first, "a queue pays for it once"
    assert sess.camera.captures > captures, "the MAP still lit the room"

    # AND IT STILL PAYS ONCE WHEN THE CAMERA REMEMBERS THE TEST'S OWN
    # COMMAND. A real V4L2 device keeps the last integration time it was
    # given, so a fingerprint derived from the read-back would differ on
    # every later item and re-buy three captures of his dark room each time.
    sess.camera_lock = {**sess.camera_lock, "exposure_time": 800.0}
    sess._camera_lock_view = lambda: dict(sess.camera_lock)   # noqa: SLF001
    asyncio.run(capture_runs.run_map(room.id, granularity="whole"))
    assert sess.lever_verdict is first, \
        "the camera moving under its own test must not re-buy the test"

    # A CAMERA REOPEN INSIDE ONE CONNECTION mints a new pose, and the
    # fingerprint carries it — so the verdict cannot be inherited across one.
    sess.pose_id = "pose-after-a-reopen"
    asyncio.run(capture_runs.run_map(room.id, granularity="whole"))
    assert sess.lever_verdict is not first
    assert sess.lever_verdict.pose_id == "pose-after-a-reopen"


def test_the_gate_goes_red_on_the_defect_it_was_written_for(monkeypatch):
    """A proof bar that cannot fail on its own defect is decoration. With
    the preflight removed, tonight's camera runs a whole map and reports
    success — which is precisely the evening this build exists to end."""
    sess = _Session(_Camera(tonight))
    room = _room()
    _wire(monkeypatch, sess, room)
    monkeypatch.setattr(capture_runs, "_preflight",
                        lambda *a, **k: _none())
    outcome = asyncio.run(capture_runs.run_map(room.id, granularity="whole"))
    assert outcome.lever == {}
    # AND THE ANSWER IT GIVES INSTEAD IS THE MISDIAGNOSIS OF THAT EVENING:
    # a camera-shaped fault reported as a room-shaped one, sending him to
    # move a camera that was standing in exactly the right place.
    assert "visible from where the phone was standing" in outcome.detail
    assert "Move to somewhere that can see them" in outcome.detail
    assert "exposure" not in outcome.detail


async def _none():
    return None


# ── 4. THE FLOOR IS THE MAP'S OWN ──────────────────────────────────────────

def test_the_signal_floor_is_the_one_a_real_emitter_must_clear():
    assert lever_selftest.Verdict().signal_floor == light_field.UNSEEN_WEIGHT


# ── 5. THE SELF-TEST DRIVES WHAT THE RUN DRIVES ────────────────────────────
#
# THE DEFECT: the self-test resolved its OWN plan over the whole room at
# whole granularity and drove `plan.emitters[0]`, however narrowly the run
# itself was scoped. On his Living Room that is one carrier — `tv-mapper`,
# a 560-px strip spanning the TV backlight AND both kitchen sconces as pixel
# ranges of one run — so a run scoped to the backlight's blocks earned its
# verdict by lighting the kitchen. The run's scope never reached the test.
#
# The `strip` here is that shape in miniature: ONE carrier, 20 pixels,
# four blocks of five, standing in for four regions of one physical strip.

BLOCKS = ["strip:blk0[0-4]", "strip:blk1[5-9]",
          "strip:blk2[10-14]", "strip:blk3[15-19]"]


def _scoped(camera, **scope_kw):
    sess = _Session(camera)
    return sess, asyncio.run(lever_selftest.run_selftest(
        _room(), _deps(sess), scope=lever_selftest.Scope.of(**scope_kw)))


def test_a_scoped_run_drives_the_scoped_emitter_not_the_first_one():
    """A run scoped to the THIRD block must light the third block. Before
    this, it lit `plan.emitters[0]` — a different part of his room."""
    _sess, verdict = _scoped(_Camera(honest), emitter_ids=[BLOCKS[2]],
                             granularity="block", block_pixels=5)
    assert verdict.proven, verdict.reason
    assert verdict.emitter_id == BLOCKS[2]
    assert verdict.emitter_id != BLOCKS[0], \
        "the whole point: never the whole-room first emitter"


def test_a_scoped_run_drives_the_FIRST_scoped_emitter_in_plan_order():
    """Deterministic, and always one the run itself is about to map."""
    _sess, verdict = _scoped(_Camera(honest),
                             emitter_ids=[BLOCKS[3], BLOCKS[1]],
                             granularity="block", block_pixels=5)
    assert verdict.emitter_id == BLOCKS[1], "plan order, not argument order"


def test_a_carrier_scoped_run_stays_inside_that_carrier():
    """A CARRIER-ONLY scope needs no shape: at whole granularity each carrier
    is exactly one emitter, that emitter IS in scope, and it puts more light
    in frame than any one of its blocks. So the run's own block granularity
    is deliberately NOT followed here — the whole carrier is driven."""
    _sess, verdict = _scoped(_Camera(honest), carrier_ids=["strip"],
                             granularity="block", block_pixels=5)
    assert verdict.proven, verdict.reason
    assert verdict.emitter_id == "strip", "the whole carrier, not a block"
    assert verdict.emitter_id not in BLOCKS


def test_a_carrier_scoped_run_still_narrows_to_that_carrier():
    """...and it is still a NARROWING: a carrier the room does not hold
    resolves nothing and fails closed, never the room's first carrier."""
    sess, verdict = _scoped(_Camera(honest), carrier_ids=["other-strip"],
                            granularity="block", block_pixels=5)
    assert verdict.verdict == mapping_refusals.LEVER_UNPROVEN
    assert verdict.emitter_id == ""
    assert "other-strip" in verdict.reason
    assert sess.camera_configs == []


def test_an_unresolvable_scope_FAILS_CLOSED_and_never_widens():
    """THE WHOLE POINT OF THE SCOPE. A verdict earned on a different emitter
    than the run maps is a confident answer about the wrong target, which is
    exactly the class this instrument exists to refuse. It reports that it
    could not check — never a check made on something else."""
    sess, verdict = _scoped(_Camera(honest), emitter_ids=["strip:blk9[45-49]"],
                            granularity="block", block_pixels=5)
    assert verdict.verdict == mapping_refusals.LEVER_UNPROVEN
    assert verdict.emitter_id == "", "no emitter was driven at all"
    assert verdict.emitter_id != BLOCKS[0]
    assert not verdict.refuses, \
        "'we could not check' is not 'we checked and it is broken'"
    assert verdict.readings == [], "and nothing was lit finding that out"
    assert "strip:blk9[45-49]" in verdict.reason
    assert "was NOT checked" in verdict.reason
    assert sess.camera_configs == [], "the camera was never even commanded"


def test_a_scope_at_the_wrong_granularity_fails_closed_too():
    """An emitter's id comes from the granularity that produced it, so a
    block id asked for at whole granularity cannot resolve — and must not
    quietly become the whole carrier."""
    _sess, verdict = _scoped(_Camera(honest), emitter_ids=[BLOCKS[0]],
                             granularity="whole")
    assert verdict.verdict == mapping_refusals.LEVER_UNPROVEN
    assert verdict.emitter_id == ""


def test_the_fail_closed_verdict_is_never_cached_so_it_cannot_stick():
    sess = _Session(_Camera(honest))
    deps = _deps(sess)
    scope = lever_selftest.Scope.of(emitter_ids=["nope"], granularity="block",
                                    block_pixels=5)
    verdict = asyncio.run(lever_selftest.ensure(_room(), deps, scope=scope))
    assert verdict.verdict == mapping_refusals.LEVER_UNPROVEN
    assert sess.lever_verdict is None


def test_an_unscoped_run_is_byte_identical_to_before_the_scope_existed():
    """EVERY caller that does not scope must behave exactly as it did: the
    whole room, whole granularity, `plan.emitters[0]`."""
    _s1, plain = _run(_Camera(honest))
    _s2, empty_scope = _scoped(_Camera(honest))
    _s3, explicit_none = _scoped(_Camera(honest), emitter_ids=None,
                                 carrier_ids=None, granularity=None,
                                 block_pixels=None)
    # AND AN UNSCOPED RUN THAT MAPS AT BLOCK GRANULARITY: the shape it will
    # map at is not a scope, so the self-test still drives the whole carrier.
    _s4, unscoped_blocks = _scoped(_Camera(honest), granularity="block",
                                   block_pixels=5)
    assert plain.emitter_id == "strip", "the whole carrier, as always"
    for other in (empty_scope, explicit_none, unscoped_blocks):
        assert other.emitter_id == plain.emitter_id
        assert other.verdict == plain.verdict
        assert [r.exposure_time for r in other.readings] == \
            [r.exposure_time for r in plain.readings]
        assert [r.weight for r in other.readings] == \
            [r.weight for r in plain.readings]


def test_an_empty_scope_is_exactly_the_default_scope():
    """Structural, not asserted by sampling: an unscoped run builds the same
    object the omitted argument defaults to."""
    assert lever_selftest.Scope.of() == lever_selftest.Scope()
    assert not lever_selftest.Scope().scoped
    assert lever_selftest.Scope.of(emitter_ids=[], carrier_ids=None) == \
        lever_selftest.Scope()


def test_the_plan_shape_follows_the_run_only_when_emitter_ids_are_named():
    """THE SHAPE IS LOAD-BEARING ONLY FOR SUB-CARRIER IDS. An emitter's id
    comes from the granularity that produced it, so a block-scoped run must
    enumerate at block granularity or its ids cannot resolve. Nothing else
    needs the shape, and every other scope enumerates at whole — where each
    carrier is one emitter and puts the most light in frame."""
    scoped = lever_selftest.Scope.of(emitter_ids=[BLOCKS[0]],
                                     granularity="block", block_pixels=5)
    assert (scoped.plan_granularity, scoped.plan_block_pixels) == ("block", 5)
    for shapeless in (
            lever_selftest.Scope.of(granularity="block", block_pixels=5),
            lever_selftest.Scope.of(carrier_ids=["strip"],
                                    granularity="block", block_pixels=5),
            lever_selftest.Scope.of(granularity="segment")):
        assert shapeless.plan_granularity == "whole"
        assert shapeless.plan_block_pixels == \
            lever_selftest.emitters_mod.DEFAULT_BLOCK_PIXELS
        # The run's own choice is still carried, untouched, for the record.
        assert shapeless.granularity != "whole"


def test_within_hands_back_the_plans_own_list_when_nothing_is_scoped():
    """THE FAIL-CLOSED GUARANTEE IS A PROPERTY OF THE LIST, which is what
    makes it structural: there is no third answer for a scoped run to widen
    to, so there is no fallback branch to forget."""
    class _E:
        def __init__(self, eid, cid):
            self.emitter_id, self.carrier_id = eid, cid

    plan = [_E("a", "c1"), _E("b", "c1"), _E("c", "c2")]
    assert lever_selftest.Scope().within(plan) is plan
    assert [e.emitter_id for e in
            lever_selftest.Scope.of(carrier_ids=["c2"]).within(plan)] == ["c"]
    assert lever_selftest.Scope.of(emitter_ids=["zz"]).within(plan) == []


# ── 6. AND THE RUN ITSELF HANDS ITS OWN SCOPE OVER ─────────────────────────

def test_run_map_gives_the_self_test_its_own_scope(monkeypatch):
    sess = _Session(_Camera(honest))
    room = _room()
    _wire(monkeypatch, sess, room)
    seen = {}

    async def spy(_room, _deps, *, requested_exposure=None, scope=None):
        seen["scope"] = scope
        return lever_selftest.Verdict(verdict=mapping_refusals.LEVER_OK)

    monkeypatch.setattr(lever_selftest, "ensure", spy)
    asyncio.run(capture_runs.run_map(room.id, granularity="block",
                                     block_pixels=5,
                                     emitter_ids=[BLOCKS[2]],
                                     carrier_ids=["strip"], remember=False))
    assert seen["scope"] == lever_selftest.Scope(
        emitter_ids=(BLOCKS[2],), carrier_ids=("strip",),
        granularity="block", block_pixels=5)


def test_run_map_unscoped_hands_over_the_default_scope(monkeypatch):
    sess = _Session(_Camera(honest))
    room = _room()
    _wire(monkeypatch, sess, room)
    seen = {}

    async def spy(_room, _deps, *, requested_exposure=None, scope=None):
        seen["scope"] = scope
        return lever_selftest.Verdict(verdict=mapping_refusals.LEVER_OK)

    monkeypatch.setattr(lever_selftest, "ensure", spy)
    asyncio.run(capture_runs.run_map(room.id, granularity="whole",
                                     remember=False))
    assert not seen["scope"].scoped
    assert seen["scope"].granularity == "whole"


def test_an_unscoped_map_at_block_granularity_self_tests_the_WHOLE_carrier(
        monkeypatch):
    """THE CASE THE FIRST PROOF MISSED. An ordinary map — the Rooms button,
    a night-queue item with no scope — runs at the room's own granularity,
    which "auto" resolves to BLOCK for a single-segment strip such as his
    TV wrap. Its self-test must still drive the whole carrier, exactly as
    before the scope existed: one 30-px block at the far end of the wrap can
    be out of shot while the strip as a whole is not, and a no-signal verdict
    earned on that block would be cached and refuse every later item."""
    sess = _Session(_Camera(honest))
    room = _room()
    _wire(monkeypatch, sess, room)
    outcome = asyncio.run(capture_runs.run_map(
        room.id, granularity="block", block_pixels=5, remember=False))
    assert outcome.lever["proven"] is True, outcome.detail
    assert outcome.lever["emitter_id"] == "strip", \
        "the whole carrier, never its first block"
    assert outcome.lever["emitter_id"] not in BLOCKS
    # AND THE MAP ITSELF STILL RAN AT THE BLOCK GRANULARITY HE ASKED FOR.
    assert outcome.status == capture_runs.STATUS_OK, outcome.detail
    mapped = [e["emitter_id"] for e in outcome.result["emitters"]]
    assert set(mapped) == set(BLOCKS), mapped


def test_an_unscoped_map_at_auto_granularity_self_tests_the_whole_carrier(
        monkeypatch):
    """The same, through the room's remembered default rather than an
    explicit choice: `auto` on this single-segment strip is `block`."""
    sess = _Session(_Camera(honest))
    room = _room()
    room.granularity, room.block_pixels = "auto", 5
    _wire(monkeypatch, sess, room)
    outcome = asyncio.run(capture_runs.run_map(room.id, remember=False))
    assert outcome.lever["emitter_id"] == "strip"
    assert outcome.status == capture_runs.STATUS_OK, outcome.detail
    assert set(e["emitter_id"] for e in outcome.result["emitters"]) == \
        set(BLOCKS)


def test_a_map_scoped_to_one_block_lights_only_that_block_end_to_end(monkeypatch):
    """THE ACCEPTANCE, on the real seam: the self-test's own measurement
    names the scoped block, and the map that follows it runs."""
    sess = _Session(_Camera(honest))
    room = _room()
    _wire(monkeypatch, sess, room)
    outcome = asyncio.run(capture_runs.run_map(
        room.id, granularity="block", block_pixels=5,
        emitter_ids=[BLOCKS[1]], remember=False))
    assert outcome.lever["proven"] is True, outcome.detail
    assert outcome.lever["emitter_id"] == BLOCKS[1]


# ── 7. AND IT BRINGS UP ONLY WHAT THE DRIVEN EMITTER NEEDS ─────────────────
#
# Narrowing the SELECTION is not enough. A substitute strip is typically
# inactive — that is why the carrier stands in front of it — so the self-test
# brings it up for the capture and puts it back. Computed over the whole
# room's plan, that brings up (and persists a stored effect onto) the
# substitute of every carrier in the room, not the one the run is about.

def _two_carrier_deps(session, brought_up: list, put_back: list):
    """Two copy-mapped carriers, each standing in front of its own
    fixture's INACTIVE direct strip — his tv-mapper's shape, twice."""
    active_now: list[str] = []

    def copy_carrier(device):
        return {"active": True, "pixel_count": 20,
                "config": {"grouping": 1, "mapping": "copy"},
                "segments": [[device, 0, 19, False]],
                "effect": {"type": "singleColor", "config": {}}}

    def direct(device, vid):
        up = vid in active_now
        return {"active": up, "pixel_count": 20,
                "config": {"grouping": 1, "mapping": "span"},
                "segments": [[device, 0, 19, False]],
                "effect": {"type": "singleColor", "config": {}} if up else {}}

    async def get_virtuals():
        return {"mapper-a": copy_carrier("fixture-a"),
                "strip-a": direct("fixture-a", "strip-a"),
                "mapper-b": copy_carrier("fixture-b"),
                "strip-b": direct("fixture-b", "strip-b")}

    async def chains():
        return {"mapper-a": [{"id": "fixture-a", "type": "wled"}],
                "mapper-b": [{"id": "fixture-b", "type": "wled"}]}

    async def activate(vid):
        active_now.append(vid)
        brought_up.append(vid)

    async def deactivate(vid):
        active_now.remove(vid)
        put_back.append(vid)

    async def open_hold(*a, **k):
        return {"held": True}

    async def close_hold():
        return None

    async def sleep(_s):
        return None

    return room_mapping.RunDeps(
        session=session, get_virtuals=get_virtuals, carrier_devices=chains,
        activate=activate, deactivate=deactivate, open_hold=open_hold,
        close_hold=close_hold, sleep=sleep, clock=lambda: 0.0,
        spectra_owns=lambda: True), active_now


def _two_carrier_room():
    return RoomMap(name="Two strips", carrier_ids=["mapper-a", "mapper-b"],
                   axis=AXIS)


def test_a_scoped_self_test_brings_up_only_the_substitute_it_drives():
    """A run scoped to one of the FIRST carrier's blocks must bring up that
    carrier's strip and no other — the second carrier's strip is a fixture
    the run never asked to touch, and bringing it up writes a stored effect
    onto it. What was brought up is put back, exactly."""
    sess = _Session(_Camera(honest))
    brought_up, put_back = [], []
    deps, active_now = _two_carrier_deps(sess, brought_up, put_back)
    verdict = asyncio.run(lever_selftest.run_selftest(
        _two_carrier_room(), deps,
        scope=lever_selftest.Scope.of(emitter_ids=["strip-a:blk1[5-9]"],
                                      granularity="block", block_pixels=5)))
    assert verdict.proven, verdict.reason
    assert verdict.emitter_id == "strip-a:blk1[5-9]"
    assert brought_up == ["strip-a"], \
        "the other carrier's substitute was never brought up"
    assert "strip-b" not in brought_up
    assert put_back == brought_up, "exactly what came up went back"
    assert active_now == [], "nothing was left rendering"


def test_a_scoped_self_test_still_darkens_every_live_virtual():
    """Narrowing what it ACTIVATES must not narrow what it DARKENS: the
    dark reference is the whole room, so the hold's scene still covers
    every live virtual plus the one strip brought up for the capture."""
    sess = _Session(_Camera(honest))
    brought_up, put_back = [], []
    deps, _active = _two_carrier_deps(sess, brought_up, put_back)
    programs = []

    async def open_hold(program, *a, **k):
        programs.append(program)
        return {"held": True}

    deps = room_mapping.RunDeps(**{**deps.__dict__, "open_hold": open_hold})
    verdict = asyncio.run(lever_selftest.run_selftest(
        _two_carrier_room(), deps,
        scope=lever_selftest.Scope.of(emitter_ids=["strip-a:blk1[5-9]"],
                                      granularity="block", block_pixels=5)))
    assert verdict.proven, verdict.reason
    assert programs, "the hold was opened"
    assert set(programs[0].virtual_ids) == {"mapper-a", "mapper-b", "strip-a"}
    assert "strip-b" not in programs[0].virtual_ids


def test_an_unscoped_self_test_on_two_carriers_brings_up_nothing():
    """Byte-identical to before the scope existed: unscoped enumerates at
    whole, where no carrier is substituted and nothing is brought up."""
    sess = _Session(_Camera(honest))
    brought_up, put_back = [], []
    deps, _active = _two_carrier_deps(sess, brought_up, put_back)
    verdict = asyncio.run(lever_selftest.run_selftest(
        _two_carrier_room(), deps,
        scope=lever_selftest.Scope.of(granularity="block", block_pixels=5)))
    assert verdict.proven, verdict.reason
    assert verdict.emitter_id == "mapper-a"
    assert brought_up == [] and put_back == []


# ── 9. the stream's own lag, measured live ─────────────────────────────────
#
# `data/kiosk-exposure-lever-no-response/report.md`, 2026-09-23: a settle
# tuned for a fast stream reads as noise on a slow one. `_measure_stream_lag`
# (the live half of `capture_settings.stream_lag_crossing`) reads
# `session.grids` directly — a plain read, never a call to `gather()` — so
# it can never disturb the alternating dark/lit toggle every OTHER test in
# this file depends on. Proven here by handing a session `.grids` ON TOP of
# the ordinary fixture, and proven NOT to interfere by every test above
# still passing unchanged (none of them sets `.grids` at all).

class _TimedGrid:
    """A frame shaped enough for `lever_selftest._grid_mean` to read: a
    timestamp and something `np.asarray(...).mean()` can reduce."""

    def __init__(self, at_s: float, value: float):
        self.at_s = at_s
        self.grid = np.full((1, 1), float(value))


class _FakeClock:
    """An ADVANCING clock/sleep pair, coupled — `_measure_stream_lag`'s own
    poll loop needs both to move together, unlike the rest of this file's
    fixed `clock=lambda: 0.0`."""

    def __init__(self):
        self.t = 0.0

    def now(self) -> float:
        return self.t

    async def sleep(self, seconds: float) -> None:
        self.t += float(seconds)


def _lag_deps(session, grids: list) -> "room_mapping.RunDeps":
    """`_deps()`'s own body, minus its fixed `clock`/`sleep` — those two
    are the one thing that helper does not let a caller override (it passes
    them positionally ahead of `**kw`), and this measurement needs an
    advancing pair."""
    session.grids = grids
    clock = _FakeClock()

    async def get_virtuals():
        return {"strip": _virtual("strip-fixture")}

    async def chains():
        return {"strip": [{"id": "strip-fixture", "type": "wled"}]}

    async def open_hold(*_a, **_k):
        return {"held": True}

    async def close_hold():
        return None

    return room_mapping.RunDeps(
        session=session, get_virtuals=get_virtuals, carrier_devices=chains,
        open_hold=open_hold, close_hold=close_hold, sleep=clock.sleep,
        clock=clock.now, spectra_owns=lambda: True)


def test_stream_lag_is_measured_and_widens_the_settles():
    """A dark room until ~1.0s (through the dark settle + baseline window),
    then a real lag before the lit plateau — comfortably inside the refusal
    bound, so the run proceeds with WIDER settles than the shipped default."""
    sess = _Session(_Camera(honest))
    grids = ([_TimedGrid(t, 0.0) for t in (0.0, 0.5, 0.9, 1.0)]
            + [_TimedGrid(t, 0.0) for t in (1.5, 2.5)]
            + [_TimedGrid(t, 90.0) for t in (3.0, 3.2, 3.4)])
    deps = _lag_deps(sess, grids)
    verdict = asyncio.run(lever_selftest.run_selftest(_room(), deps))
    assert verdict.proven, verdict.reason
    assert verdict.stream_lag_s is not None
    assert verdict.stream_lag_s == pytest.approx(2.0, abs=0.2)
    assert verdict.stream_lag_s <= cs.STREAM_LAG_REFUSAL_S
    assert any("dark/lit settles were widened" in n for n in verdict.notes)
    assert f"{verdict.stream_lag_s:g}s" in verdict.reason, (
        "the stream lag is quoted on the verdict text too")


def test_a_stream_that_never_delivers_a_second_sample_refuses():
    """The one case `stream_lag_crossing` can genuinely never resolve: real
    light DID appear (one sample clears the baseline — `had_signal`) but
    fewer than two post-write frames ever arrived, for the WHOLE sample
    window, so no crossing can be confirmed — frames have essentially
    stopped, not merely slowed. Nothing further was measured."""
    sess = _Session(_Camera(honest))
    # NONE of the dark/baseline samples sit AT `write_at` (1.0 = the dark
    # settle 0.7 plus the baseline window 0.3) — an edge sample there would
    # double as the first POST-write sample too and manufacture a second
    # one this scenario deliberately does not have.
    grids = ([_TimedGrid(t, 0.0) for t in (0.0, 0.4, 0.8)]
            + [_TimedGrid(1.4, 40.0)])
    deps = _lag_deps(sess, grids)
    verdict = asyncio.run(lever_selftest.run_selftest(_room(), deps))
    assert verdict.verdict == mapping_refusals.LEVER_STREAM_LAG
    assert verdict.refuses and not verdict.proven
    assert verdict.readings == []
    assert "delivered stream" in verdict.reason
    assert "Nothing was written" in verdict.reason


def test_no_real_signal_is_not_misdiagnosed_as_a_slow_stream():
    """A lamp that never shows ANY light above its own dark baseline —
    tonight's shape, generalised — is indistinguishable from a dead lever
    by this measurement alone, and refusing here would send whoever reads
    it to fix the wrong thing (a slow stream) instead of the real one (no
    signal). So this falls through UNWIDENED to the ordinary three
    regimes, which are what actually judge it — here, a camera whose
    light genuinely does follow its command, so the run still proves it."""
    sess = _Session(_Camera(honest))
    grids = [_TimedGrid(t, 0.0) for t in (0.0, 0.5, 1.0, 1.5, 2.0, 2.5)]
    deps = _lag_deps(sess, grids)
    verdict = asyncio.run(lever_selftest.run_selftest(_room(), deps))
    assert verdict.verdict != mapping_refusals.LEVER_STREAM_LAG
    assert verdict.stream_lag_s is None
    assert verdict.proven, verdict.reason
    assert not any("dark/lit settles were widened" in n for n in verdict.notes)


def test_a_session_with_no_grids_is_byte_identical_to_before():
    """Every OTHER fake session in this file has no `.grids` at all — this
    proves that explicitly, rather than only by inference from every other
    test still passing: no measurement is attempted, nothing is widened,
    and nothing refuses on it."""
    sess = _Session(_Camera(honest))
    assert getattr(sess, "grids", None) is None
    verdict = asyncio.run(lever_selftest.run_selftest(_room(), _deps(sess)))
    assert verdict.proven
    assert verdict.stream_lag_s is None


def test_an_untested_connection_runs_the_self_test_on_its_first_map(monkeypatch):
    """A new `hello` leaves `unproven` on the session (DJ's open item
    selftest-verdict-survives-reconnect). That must neither refuse the run nor
    count as a cached answer."""
    sess = _Session(_Camera(honest))
    sess.lever_verdict = lever_selftest.untested(sess)
    assert sess.lever_verdict.verdict == mapping_refusals.LEVER_UNPROVEN
    assert not sess.lever_verdict.refuses
    room = _room()
    _wire(monkeypatch, sess, room)
    outcome = asyncio.run(capture_runs.run_map(room.id, granularity="whole"))
    assert outcome.status == capture_runs.STATUS_OK, outcome.detail
    assert outcome.lever["proven"] is True
    assert sess.lever_verdict.proven
