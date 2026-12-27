"""NAMED REFUSALS FOR THE MAPPING PATH — the standard the exposure lock set.

THE LIVE FAILURE THIS EXISTS FOR (his first real run, 2026-08-31):
`POST /api/rooms/{id}/map` raised `fx_seam.RoomReleased` out of
`room_mapping.live_virtual_ids` and reached him as a bare 500 with a stack
trace — for a condition this system ANTICIPATES. The ambient phase field
already names it ("unavailable"), the ownership bar shows it, and the way
back is one press. A stack trace tells him none of that.

THE BAR, and it was already met one module over: `mapping_session` refuses a
camera that cannot lock exposure BY NAME, saying which browser and which
capability. Everything on this path is held to the same standard — every
expected condition is a sentence that says what happened and what to do
next, in his words, never an exception class leaking through a 500.

WHAT COUNTS AS EXPECTED HERE: an ownership state (released to Home
Assistant, or a handover mid-flight), an ownership loss DURING a run, the
hold's own 3-minute ceiling, a fixture that stops answering mid-run, an
empty emitter set, a phone that goes away, a camera that cannot resolve the
composition it is being asked to read back, a room whose own light moved
while a gray-code stack was being read (`ambient_drift` — the window), and — since the unattended
capture client — a capture MACHINE with no usable camera, a session that
never arrives or does not come back, and a queue somebody stopped — and,
since the night-run seam, a sleep-window start arriving while SPECTRA does
not hold the room, or with no night queue declared. Plus one
WARNING, which is a different thing from a refusal: a map that will come out as a single piece
still runs and is still worth keeping, it just cannot show a wave. Each has a sentence below or is
confirmed to have one at its own site. Since the wire-frame raise of
2026-09-01 that list also carries the camera's own PER-RUN SETTINGS: a
client that sends a frame bigger than its camera, a client that never
adopts the frame size a run needs, one of the four PINNED LEVERS
(integration time, gain, white balance temperature, focus) the camera would
not take, and an integration time so long the protocol cannot average its
frames. And since the LEVER SELF-TEST, one more that is a MEASUREMENT
rather than a read-back: a camera whose exposure control does not reach its
sensor (`lever_not_connected`, with `LEVER_REFUSING` naming the verdicts
that stop a run and the two that deliberately do not). Plus one FACT,
`unseen_note`, which is neither: an emitter whose light this pose could not
see ran perfectly well and is worth recording as such (`pose_changed_note`
is the second one). And since the CALIBRATION RECORD, four verdict words
about a pose (`POSE_MATCH` / `POSE_CAMERA_MOVED` / `POSE_ROOM_CHANGED` /
`POSE_CANNOT_TELL`) of which exactly ONE refuses a re-run — see
`POSE_REFUSING` and `pose_verdict_sentence`, and
`spectra/services/pose_fingerprint.py` for why a changed room and an
inconclusive answer deliberately do not. And since the BROWSER'S DEMOTION,
one that is about WHICH CLIENT is holding the camera rather than about the
camera itself: a calibration-grade run asked for on a browser session
(`browser_not_calibration_grade`, with `calibration_source_note` as its
positive twin — a page that can refuse for the right reason should also be
able to say whose camera it is about to use). What is NOT expected — a genuine bug
— still raises, and should: a sentence invented for it would be a lie.

ONE WORDING PER CONDITION, here, so the route, the run and the page cannot
disagree about what happened — the same reason `mapping_session.
lock_refusal` is a single string rather than three that drifted apart.
"""
from __future__ import annotations

from typing import Optional

#: What a run reports when the room changes hands underneath it. Both halves
#: matter: the already-captured footprints are KEPT (a partial map is worth
#: something; a discarded one is worth nothing), and the sentence says so.
MID_RUN_LOSS = (
    "The lights were handed over part-way through, so mapping stopped there. "
    "Everything measured before that is kept — take the room back on the "
    "ownership bar and press Start mapping again to finish the rest.")

#: The hold's absolute ceiling (flare_preview_hold.MAX_HOLD_DURATION_S).
#: Reachable by a long run, and previously surfaced as the bare word
#: "max_duration" inside "the room could not be held: ...".
HOLD_CEILING = (
    "The room ran out of its held time before this run finished. Everything "
    "measured so far is kept — press Start mapping again to carry on, or map "
    "fewer parts at once (the plan says how many, and how long, before you "
    "press).")


def too_long_refusal(estimate_s: float, hard_cap_s: float) -> str:
    """A run whose own estimate is past the hard cap on ONE held room,
    refused BEFORE the room goes dark and never silently truncated.

    THE SHAPE OF THE ANSWER MATTERS: this names the cost and hands the
    choice back. It must never propose (or perform) a coarser granularity
    on his behalf — granularity and block size are HIS decisions, and a
    surprising value is a decision, not an error. The plan line already
    carries pieces, minutes and the ceiling; this sentence says which
    bound was crossed and by how much."""
    return (f"This run would hold the room dark for about "
            f"{estimate_s / 60.0:.0f} minutes, and one continuous hold is "
            f"capped at {hard_cap_s / 60.0:.0f}. Nothing was written. Map "
            f"part of the room at a time — leave some carriers out of this "
            f"run and map them in a second pass — or choose a setting that "
            f"gives fewer pieces; the plan shows the cost of each before you "
            f"press.")


def ownership_refusal(exc: BaseException) -> Optional[str]:
    """The sentence for an ownership refusal from `fx_seam`, or None when
    this is not one — in which case the caller must let it raise. Matched on
    the CLASS, not on message text, so a reworded refusal upstream cannot
    silently stop being recognised here.

    Imported lazily: this module is reached from the API layer, and
    `fx_seam` pulls in the whole write path."""
    from spectra.services import fx_seam
    if isinstance(exc, fx_seam.RoomReleased):
        return ("The lights are released (managed from Home Assistant right "
                "now), so nothing here can turn a fixture on to photograph "
                "it. Take the room back on the ownership bar, then press "
                "Start mapping again.")
    if isinstance(exc, fx_seam.HandoverInProgress):
        return ("The lights are changing hands right now, so mapping is "
                "refused until that lands. Give it a moment, then press "
                "Start mapping again.")
    return None


def hold_refusal(reason: str) -> str:
    """What a refused hold means, in his words. `reason` is the hold seam's
    own machine word."""
    if reason == "max_duration":
        return HOLD_CEILING
    if not reason or reason == "no writes":
        return ("The room could not be held for this measurement — nothing "
                "was rendering to take a snapshot of. Check that Disco Lights is "
                "driving the lights, then press Start mapping again.")
    return f"The room could not be held for this measurement: {reason}"


def unresolvable_composition(report: dict, width: int, height: int, *,
                             target_label: str = "") -> str:
    """THE CAMERA CANNOT READ THIS TARGET — refused two captures in, before
    the room is held dark for the other twenty.

    THE LIVE FAILURE THIS EXISTS FOR (2026-09-01, both runs of the
    commissioning test on his tv-mapper): the whole 736-pixel composition
    imaged into a few dozen camera pixels, so every pattern and its
    inverse landed on the SAME camera pixels and cancelled. The run spent
    ~42 seconds, decoded 0 of 736, and the frozen table read that as
    "occlusion or blob-merge" — an attribution pointing at his room for
    what was an instrument pointed at something it cannot resolve.
    `gray_code.MIN_CAMERA_PX_PER_INDEX` carries the arithmetic.

    IT SAYS WHICH OF TWO THINGS IT IS, because a different act clears each
    and because they indict different things:

      IMPOSSIBLE  below the Nyquist bar. Nothing can be decoded however
                  bright the room is. At the 320x180 the wire carried until
                  2026-09-01 his whole 736-pixel composition was ALWAYS
                  this, from any pose: the frame's entire perimeter is
                  1,000 camera pixels and the composition needs ~1,472.
      MARGINAL    above that bar but inside RESOLUTION_SAFETY_FACTOR of it.
                  A decode here would SUCCEED and be WRONG — a low bit
                  flipped by a fraction of a pixel lands, by gray code's own
                  guarantee, on a plausible NEIGHBOUR. The captain's ruling
                  on splitting the run per fixture: "marginal is the state
                  that produces a confident wrong answer". At 320x180 his
                  ring alone — 560 pixels needing ~1,120 camera pixels of a
                  frame whose whole border is ~1,000 — was this one.

    BOTH SENTENCES QUOTE THE FRAME SIZE THEY WERE MEASURED AT, from the
    caller's own `width`/`height`, which is why the wire-frame raise moved
    the numbers without touching this function: the commissioning read now
    asks for 1920x1080 (`capture_settings`), where the same wrap carries
    ~4,600 camera pixels and the same composition clears the margin with
    2.5x to spare. A refusal here after the raise is a REAL pose problem —
    too far away, or too much of the frame spent on the rest of the room —
    and no longer an arithmetic impossibility.

    THE SHAPE OF THE ANSWER, the same discipline `too_long_refusal` keeps:
    name the measurement, name the bar, and hand back the choice. It never
    quietly commissions a coarser version of what was asked for — WHAT is
    being commissioned is his decision, and the frozen table judges the
    target's own pixel count because that is what the stored mapper says.
    """
    from spectra.services import gray_code

    lit = int(report.get("lit_pixels") or 0)
    total = int(report.get("total") or 0)
    needed = int(report.get("needed_camera_px") or 0)
    safe = int(report.get("safe_camera_px") or 0)
    per = float(report.get("camera_px_per_index") or 0.0)
    verdict = str(report.get("verdict")
                  or gray_code.RESOLUTION_IMPOSSIBLE)
    what = f"{target_label} " if target_label else ""
    subject = target_label or "the composition"
    if lit <= 0:
        return (f"The camera saw no light from {subject} at all: with every "
                f"one of its {total} pixels turned on, not one camera pixel "
                f"came out brighter than the dark reference. Nothing was "
                f"measured and nothing was written. Check the phone is "
                f"pointed at the television, that the fixtures actually lit, "
                f"and that the frame is not so dark the difference rounds "
                f"away — then press Commission again.")
    if verdict == gray_code.RESOLUTION_MARGINAL:
        return (f"MARGINAL, so this run refused rather than guessing. From "
                f"where the phone is standing, {what}images {lit} camera "
                f"pixels for its {total} — about {per:.2f} each, which "
                f"clears the {report.get('min_camera_px_per_index')} "
                f"absolute minimum but not the "
                f"{report.get('safe_camera_px_per_index')} this instrument "
                f"insists on ({safe} camera pixels, of the {width}x{height} "
                f"frame the phone sends). In that band a decode SUCCEEDS "
                f"and is WRONG: one bit flipped by a fraction of a pixel "
                f"lands on a neighbouring LED, so the answer comes back "
                f"confident and plausible and untrue — which is the one "
                f"outcome a ground-truth test must never produce. Nothing "
                f"was written. Move the phone closer, or commission a "
                f"smaller piece — one fixture, or one segment — then press "
                f"Commission again.")
    return (f"From where the phone is standing, this camera cannot tell "
            f"{subject}'s pixels apart. With all {total} of them on, "
            f"{'it' if target_label else 'the composition'} lights {lit} "
            f"camera pixels — about {per:.2f} per pixel, where reading them "
            f"back needs about {report.get('min_camera_px_per_index')} each "
            f"({needed} in total, of the {width}x{height} frame the phone "
            f"sends). Below that, a pattern and its opposite land on the "
            f"same camera pixels and cancel, so nothing can be decoded "
            f"however bright the room is. Nothing was written. Move the "
            f"phone closer, frame just the television, or commission a "
            f"smaller piece — one fixture, or one segment — then press "
            f"Commission again.")


# ── THE CAMERA'S PER-RUN SETTINGS ──────────────────────────────────────────
#
# Since 2026-09-01 a run may ask the camera for a bigger wire frame (the
# commissioning read needs 1920x1080 to tell 736 LEDs apart) and for a
# manual integration time and gain. `spectra/services/capture_settings.py`
# is the binding statement for all three. Each has a way of not happening,
# and each of those ways is an EXPECTED condition with a sentence here.


def upscaled_frame(width: int, height: int, source_w: int,
                   source_h: int) -> str:
    """A CLIENT SENT A FRAME BIGGER THAN THE CAMERA IT CAME FROM. Named and
    dropped, never counted.

    WHY THIS IS A REFUSAL AND NOT A SHRUG: `gray_code.resolution_report`
    counts CAMERA PIXELS, so pixels invented by interpolation would inflate
    the count and a target that cannot be resolved would report that it can
    — which is exactly the confident-wrong-answer the MARGINAL verdict
    exists to refuse, arriving through a side door. A bigger picture of the
    same 720p image is not more detail.

    Both shipped clients pick their own rung with
    `capture_settings.choose`, which cannot produce this; a client that
    reaches it is a client that ignored its own camera."""
    return (f"the camera sent a {width}x{height} frame from a "
            f"{source_w}x{source_h} image, so most of it is interpolation "
            f"rather than detail. Frames like that are dropped, not counted: "
            f"a decode measures how many CAMERA pixels see each LED, and "
            f"invented pixels would make an unreadable target look readable. "
            f"Set the capture client's --capture-size to what this camera "
            f"really produces, or use a camera that reaches the size the run "
            f"asked for.")


def frame_size_not_adopted(want: tuple, got: tuple, source: tuple,
                           pending: int) -> str:
    """The run asked for a bigger frame and the client never sent one.

    A client that CAN'T reach the size is not this: it downgrades honestly
    to the largest rung its camera has and the run carries on at that size,
    saying which it got. This is the client that never answered at all — an
    old page still running from a cached bundle, a capture client from
    before the ladder existed — and the honest act is to refuse rather than
    read a 1080p question out of 320x180 frames."""
    src = (f" (its camera reports {source[0]}x{source[1]})"
           if source and source[0] else "")
    return (f"this run needs {want[0]}x{want[1]} frames and the camera is "
            f"still sending {got[0]}x{got[1]}{src}. Nothing was measured and "
            f"nothing was written. Reload the Rooms page (an old tab keeps "
            f"its cached copy of the capture code), or restart the capture "
            f"client, then press again — {pending} frame"
            f"{'' if pending == 1 else 's'} arrived at the old size while "
            f"this run waited.")


def manual_camera_unavailable(refused: list, request: dict,
                              lock: dict) -> str:
    """A run asked for a manual integration time or gain and the camera did
    not take it.

    THE SAME RULE THE EXPOSURE LOCK LIVES BY, one lever further: a returning
    write call is never evidence, so this fires on the READ-BACK. Measuring
    under whatever the camera decided instead, while reporting the numbers
    that were asked for, is the one thing this path must never do — a
    comparison between two exposure regimes is worthless if one of them
    quietly did not happen.

    A run that asked for NEITHER lever never reaches this: converge-then-
    freeze is still the default and a camera with no manual controls maps
    exactly as it always has."""
    asked = []
    if request.get("exposure_time") is not None:
        asked.append(f"integration time {request['exposure_time']} "
                     f"(x100 us, i.e. {request['exposure_time'] * 1e-4:.4g}s)")
    if request.get("gain") is not None:
        asked.append(f"gain {request['gain']}")
    got = []
    if lock.get("exposure_time") is not None:
        got.append(f"integration time {lock['exposure_time']}")
    if lock.get("gain") is not None:
        got.append(f"gain {lock['gain']}")
    ranges = []
    if lock.get("exposure_time_range"):
        ranges.append(f"integration time {lock['exposure_time_range'][0]:g}"
                      f"..{lock['exposure_time_range'][1]:g}")
    if lock.get("gain_range"):
        ranges.append(f"gain {lock['gain_range'][0]:g}"
                      f"..{lock['gain_range'][1]:g}")
    return ("this run asked the camera for " + (" and ".join(asked) or "manual settings")
            + ", and the camera did not take "
            + ("them" if len(asked) > 1 else "it") + ": "
            + ("; ".join(str(r) for r in refused) or "no control answered")
            + ". " + (f"It reports {', '.join(got)}. " if got else "")
            + (f"This camera offers {', '.join(ranges)}. " if ranges else "")
            + "Nothing was measured and nothing was written — a run that "
              "reported the numbers it asked for while measuring under "
              "whatever the camera chose instead would be worse than no run. "
              "Ask for a value inside this camera's own range, or run without "
              "the manual levers (the default is still: let the exposure "
              "settle on the scene, then freeze it).")


#: THE LEVER SELF-TEST'S OWN VERDICT WORDS. Named here, beside every other
#: expected condition, so the self-test, the run that refuses on it and the
#: page that shows it cannot describe the same measurement three ways.
LEVER_OK = "ok"
LEVER_NO_SIGNAL = "no_signal"
LEVER_NO_RESPONSE = "no_response"
LEVER_DRIFT = "drift"
#: THE STREAM'S OWN LAG measured longer than this protocol's settles can
#: absorb (`capture_settings.STREAM_LAG_REFUSAL_S`) — 2026-09-23,
#: `data/kiosk-exposure-lever-no-response/report.md`. A MEASUREMENT, exactly
#: like the three above: the delivered stream itself was watched and timed,
#: not merely read back.
LEVER_STREAM_LAG = "stream_lag"
LEVER_UNPROVABLE = "unprovable"
LEVER_UNPROVEN = "unproven"
#: The verdicts that stop a calibration-grade run, and every one of them is
#: a MEASUREMENT. The two that do NOT are deliberate: "we could not check"
#: is not "we checked and it is broken" — the same distinction `night_exit`
#: draws between DARK and UNKNOWN, and `witness` between contaminated and
#: witness_unavailable. Refusing on a check we could not make would invent
#: a fault.
#:
#: A CAMERA THAT WOULD NOT TAKE THE TEST'S OWN COMMANDS is `unprovable`,
#: not a refusal, and deliberately so: the run may not have asked for that
#: lever at all, and its own `camera_refusal` gate still stops it by name
#: if it did.
LEVER_REFUSING = (LEVER_NO_SIGNAL, LEVER_NO_RESPONSE, LEVER_DRIFT,
                  LEVER_STREAM_LAG)


#: THE NAMED FIRST CHECK for a lever verdict whose readings disagree, when
#: the client holding the camera has not said its frames are fresh. FIRST
#: is the whole point — the same discipline `SCONCE_MAINS_FIRST_CHECK`
#: exists for. Two identical commands ten-thousand-fold apart is not a
#: sensor's behaviour; it is what a queued transport looks like, and
#: sending somebody to look at a working camera instead is the hour this
#: sentence exists to save.
STALE_STREAM_FIRST_CHECK = (
    "FIRST, THE CAMERA HOST'S OWN BUILD: this client did not say its "
    "frames are fresh, which means it predates the transport drain in "
    "spectra/capture_client/camera.py. A client that queues whole frames "
    "hands back a frame stamped after the lamp write that was taken "
    "BEFORE it — measured on 2026-09-02 at up to 19 frames, 3.8 seconds "
    "at 5 fps, which is longer than a whole capture phase — so two "
    "identical commands land on opposite sides of that boundary and "
    "disagree by any factor at all. Update the capture client on this "
    "machine and run this again before looking at the camera.")


def stale_frame_pipeline(host: str = "") -> str:
    """A FACT, never a refusal: this client has not promised that a frame
    it sent is the newest one it had.

    Not a refusal because it is not a measurement — it is a build's
    silence, and a browser (which cannot answer at all) is already refused
    earlier and for a broader reason. It is carried so a reading that
    cannot be accounted for is EXPLAINED rather than mysterious, which is
    the same reason `unseen_note` and `witness_unavailable` exist."""
    who = f"the capture client on {host}" if host else "this capture client"
    return (f"{who} did not report whether its frames are fresh, so a "
            f"reading taken through it cannot be shown to be of the moment "
            f"it was taken in. Frames may have been queued in its "
            f"transport and captured before the light write they are "
            f"credited to. Nothing is refused on this — it is a build's "
            f"silence, not a measurement.")


def lever_untested_on_connection() -> str:
    return ("The exposure self-test has not run on this camera connection; "
            "the next calibration-grade run tests it.")


def lever_not_connected(verdict: dict) -> str:
    """THE SETTING IS NOT THE LIGHT — the sentence for a camera that took
    its exposure control and did nothing with it.

    THE LIVE FAILURE THIS EXISTS FOR (2026-09-01, the browser path): three
    integration times were commanded — 10 ms, 60 ms and 200 ms, a factor of
    twenty end to end — and the driver echoed every one of them back
    without complaint while the measured light stayed flat at the noise
    floor (footprint weights 0.0, 0.0014 and 0.0051, against the
    `light_field.UNSEEN_WEIGHT` of 1.0 an emitter must clear to count as
    seen at all). Every read-back said yes. Nothing about the light did. An
    evening of calibration went into a camera that was measuring its own
    mood.

    So the refusal quotes BOTH measurements and both commands, and says
    what it means in plain words: a run through this camera would not be
    measuring the room."""
    a, b = _lever_pair(verdict)
    kind = verdict.get("verdict")
    head = (f"the camera's exposure control is not reaching the sensor. "
            if kind == LEVER_NO_RESPONSE else
            f"the camera measured no usable light at either commanded "
            f"exposure. " if kind == LEVER_NO_SIGNAL else
            f"the camera's sensitivity moved between two IDENTICAL "
            f"commanded settings. ")
    return (
        head
        + f"Commanded {a} and measured {_lever_weight(verdict, 0)}; "
          f"commanded {b} and measured {_lever_weight(verdict, 1)}"
        + (f"; commanded {b} again and measured "
           f"{_lever_weight(verdict, 2)}" if len(verdict.get('readings') or []) > 2
           else "")
        + ". "
        + ("A sensor that obeys its own integration time puts more light in "
           "the frame when it is given more time; this one did not, so what "
           "a calibration through it measured would be the camera's mood, "
           "not the room. Nothing was written."
           if kind in (LEVER_NO_RESPONSE, LEVER_DRIFT) else
           _no_signal_words(verdict)
           if kind == LEVER_NO_SIGNAL else
           "The driver refused the commanded controls, so there is no "
           "regime to measure in. Nothing was written.")
        + (" " + STALE_STREAM_FIRST_CHECK
           if verdict.get("fresh_frames") is False else "")
        + " (spectra/services/lever_selftest.py; the driver's own read-back "
          "passed — this is the measurement it cannot make.)")


def _no_signal_words(verdict: dict) -> str:
    """WHAT "the camera saw nothing" MEANS, and it depends on whether the
    exposure was capped.

    Uncapped it has always had two explanations — the pose, or a dead
    exposure control — and the sentence sends a reader to the aim first.
    Since the SHORT-EXPOSURE REGIME (2026-09-09,
    `spectra/services/short_exposure.py`) there is a THIRD, and on his own
    camera it is the likeliest: the room genuinely does not put enough light
    in the frame in the time this camera can hold steady. That is the
    honest report the brief asks for — a stated result, never a pass, and
    never bought by lowering `light_field.UNSEEN_WEIGHT`.

    IT STILL REFUSES. This changes the words, not the verdict: NO_SIGNAL is
    in `LEVER_REFUSING` and stays there."""
    two = ("Either this pose sees none of that emitter's light, or the "
           "exposure control is doing nothing — and either way a "
           "calibration taken through it would measure nothing. Check the "
           "aim first, then the camera.")
    ceiling = verdict.get("ceiling") or {}
    if not ceiling.get("units") or not ceiling.get("commandable"):
        return f"{two} Nothing was written."
    return (
        f"{two} And since 2026-09-09 there is a THIRD reading, which on a "
        f"capped camera is often the likeliest: there may simply not be "
        f"enough light for the time this camera can hold. "
        f"{ceiling.get('sentence') or ''} The fixture was already at full "
        f"firmware brightness for the measurement and the lamp was already "
        f"full white, so there is no more light to give it from this side — "
        f"moving the camera closer, or giving that emitter more of the "
        f"frame, is what would change the answer. Nothing was written, and "
        f"the floor was not lowered to make it pass.")


def stream_lag_too_high(lag_s: Optional[float], bound_s: Optional[float] = None
                        ) -> str:
    """THE DELIVERED STREAM ITSELF IS TOO SLOW FOR THIS PROTOCOL, found
    2026-09-23 (`data/kiosk-exposure-lever-no-response/report.md`): a kiosk
    camera held at 1920x1080/5fps took 1.4-2.1s to show ANY change — a
    control write or a scene change alike — which is longer than the
    self-test's own dark/lit settles, so its "dark" reference still showed
    the previous lit lamp and its "lit" capture was mostly the dark room.
    Both that night's refusals (`no_response`, twice) were measurements of
    that gap, not of the lever.

    Distinct from `lever_not_connected`'s own three verdicts: those compare
    two commanded regimes and find the SENSOR did not respond; this compares
    a single change against the CLOCK and finds the delivered stream itself
    took too long to show it — a property of the transport/frame-size mode,
    not of the exposure control."""
    from spectra.services import capture_settings
    bound = (bound_s if bound_s is not None
             else capture_settings.STREAM_LAG_REFUSAL_S)
    if lag_s is None:
        measured = (f"never showed the change inside a "
                    f"{capture_settings.STREAM_LAG_SAMPLE_WINDOW_S:g}s window "
                    f"— at least that long")
    else:
        measured = f"took {lag_s:g}s"
    return (
        f"this camera's delivered stream {measured} to show a lamp stepping "
        f"from black to lit, longer than the {bound:g}s this protocol's "
        f"settles can absorb. A dark reference taken on this schedule would "
        f"still show the previous lamp, and a lit capture would be mostly "
        f"the dark room, so nothing further was measured. This is a "
        f"property of the HELD STREAM (a slow frame size, or a UVC mode "
        f"with a long frame interval), not of the exposure lever itself — "
        f"see `spectra/services/capture_settings.stream_lag_crossing`. "
        f"Nothing was written.")


def commission_stream_lag(lag_s: Optional[float], bound_s: Optional[float] = None,
                          *, measured: bool = True) -> str:
    """THE SAME FINDING AS `stream_lag_too_high`, on the COMMISSIONING
    READ's own stream and with its own consequence — House's HOUS-372-8
    review, 2026-12-25.

    `_capture` waited a fixed `commissioning.SETTLE_S` before every picture
    while this camera's delivered stream was often 1.1-1.5s behind the
    room, so a reading could COMPLETE and store a wrong result: Sep 24's
    two sconce readings stored verdict `fail` (19 of 88 and 10 of 88 pixels
    seen) and their "full" pictures multiply out to one lit frame in four.
    The run now measures the lag at its own read size and widens every
    settle to absorb it — and past the bound, or with no number at all, it
    REFUSES here instead.

    WHY COMMISSIONING REFUSES ON "no number" WHERE THE LEVER SELF-TEST
    PROCEEDS: the lever's next act is three more measurements that JUDGE
    the camera, so a no-signal camera gets a better sentence from them than
    a transport diagnosis would be. Commissioning's next act is a reading
    that gets STORED, and a stored reading taken through an unmeasured lag
    is precisely the Sep 24 pair."""
    from spectra.services import capture_settings
    bound = (bound_s if bound_s is not None
             else capture_settings.STREAM_LAG_REFUSAL_S)
    if not measured or lag_s is None:
        measured_phrase = (
            f"never showed a lamp stepping from black to lit inside a "
            f"{capture_settings.STREAM_LAG_SAMPLE_WINDOW_S:g}s window, so "
            f"how far behind the room it is could not be measured at all. "
            f"That is either a stream slower than the window itself or a "
            f"composition this pose cannot see; either way there is no "
            f"number to widen the settles by")
    else:
        measured_phrase = (
            f"took {lag_s:g}s to show a lamp stepping from black to lit, "
            f"longer than the {bound:g}s this protocol's settles can "
            f"absorb")
    return (
        f"this camera's delivered stream {measured_phrase}. A reading taken "
        f"on this schedule would difference pictures of DIFFERENT scenes — "
        f"its dark reference still showing the previous pattern and its lit "
        f"captures mostly the step before — and it would COMPLETE, storing "
        f"a confident wrong answer rather than refusing. So nothing was "
        f"read and nothing was judged; the room is back as it was. This is "
        f"a property of the HELD STREAM (a slow frame size, or a UVC mode "
        f"with a long frame interval), not of the room or the pose — see "
        f"`spectra/services/stream_lag.py`.")


def _lever_pair(verdict: dict) -> tuple[str, str]:
    readings = verdict.get("readings") or []
    words = []
    for i in (0, 1):
        if i < len(readings):
            e = readings[i].get("exposure_time")
            words.append(f"an integration time of {e} (x100 us, "
                         f"{(e or 0) * 1e-4:.4g}s)" if e is not None
                         else "the camera's own converged exposure")
        else:
            words.append("nothing")
    return words[0], words[1]


def _lever_weight(verdict: dict, index: int) -> str:
    readings = verdict.get("readings") or []
    if index >= len(readings):
        return "nothing"
    r = readings[index]
    if not r.get("ok"):
        return f"no reading ({r.get('reason') or 'unknown'})"
    # The floor rides on the verdict rather than being imported, so the
    # sentence quotes the number the test actually judged against.
    floor = float(verdict.get("signal_floor") or 0.0)
    w = float(r.get("weight") or 0.0)
    return (f"{w:.3f} ({'above' if w >= floor else 'below'} the {floor:g} an "
            f"emitter must clear to count as seen)")


def exposure_too_long(exposure_s: float, fps: float, min_frames: int,
                      max_capture_s: float) -> str:
    """The requested integration time is so long that even the longest
    capture window cannot average `min_frames`.

    A sensor integrating for E seconds delivers at most 1/E frames a
    second — no tap rate or window length changes that — so past a point
    the honest answer is that this exposure and this protocol cannot both
    happen. Refused BEFORE the room goes dark, in the shape
    `too_long_refusal` already keeps: name the measurement, name the bound,
    hand the choice back."""
    return (f"an integration time of {exposure_s:.3g}s gives at most "
            f"{fps:.2f} frames a second, so averaging the {min_frames} "
            f"frames a capture needs would take longer than the "
            f"{max_capture_s:g}s a single capture window is allowed. Nothing "
            f"was written. Ask for a shorter integration time, or raise the "
            f"gain instead — it costs noise rather than frames.")


def ambient_drift(track: dict, *, target_label: str = "",
                  stage: str = "", signature: Optional[dict] = None) -> str:
    """THE LIGHT IN THE ROOM CHANGED WHILE THE READING WAS BEING TAKEN.

    THE LIVE FAILURE THIS EXISTS FOR (2026-09-01, his first per-fixture
    run): the phone was pointed at the right sconce with A WINDOW IN VIEW,
    in daylight, with cloud moving. The pose was fine — the resolution gate
    passed honestly at 5.375 camera pixels per index. The decode still came
    back 34 of 88, 22 of those in the wrong order, and 30 camera pixels
    decoded confidently to indices that do not exist. Cloud changed the
    daylight BETWEEN a pattern and its inverse, and lit-minus-dark cannot
    subtract a reference that moved underneath it. The frozen table read
    that as an instrument-indicted fail, which is true and useless: it
    needs somebody to remember today to know it meant the window.

    SO IT IS SAID IN HIS OWN NOUNS. Not "ambient instability" — the window,
    the shots, and the three things he can actually do about it: shade it,
    frame it out of view, or wait until dark. The measured drift and the
    bound travel with the sentence so the boundary is inspectable rather
    than a number buried in a module.

    IT SAYS WHERE IT STOPPED, because that is the difference between a run
    that spent his room's dark time and one that did not: the gate refuses
    on the first capture that breaks the bound, not at the end.

    `signature` is the cheap cross-check
    (`gray_code.confident_wrong_signature`) when a whole stack happens to
    exist at the moment of refusal — the decode's own out-of-range pixels
    CONFIRMING that two different scenes were compared. It is a
    confirmation of a refusal that already stands on its own measurement,
    never the thing the refusal rests on, and it is simply absent when the
    gate refused early — which is the normal, cheaper case."""
    worst = (track or {}).get("worst") or {}
    bound = float((track or {}).get("bound") or 0.0)
    drift = float((track or {}).get("max_drift") or 0.0)
    peak = float((track or {}).get("peak") or 0.0)
    what = f"{target_label} " if target_label else ""
    where = stage or str(worst.get("label") or "")
    kind = str(worst.get("kind") or "")
    tile = str(worst.get("worst_tile") or "")

    if kind.startswith("pair"):
        between = (f"between one pattern and its opposite "
                   f"({worst.get('pair_label') or 'the pair before it'} and "
                   f"{where})")
    else:
        between = f"between the first shot of the stack and {where or 'a later shot'}"
    corner = (f", strongest in one corner of the frame (tile {tile})"
              if kind.endswith("regional") and tile else "")

    lines = [
        f"THE LIGHT IN THE ROOM CHANGED WHILE {('THE ' + target_label.upper()) if target_label else 'THIS'} "
        f"WAS BEING READ, so this run stopped rather than measuring the "
        f"weather. Something in frame that is not {what or 'the fixture'}"
        f" — a window is the usual one — moved by {drift:.1f} grey levels "
        f"{between}{corner}, where this reading can only survive {bound:.1f} "
        f"(a tenth of the {peak:.1f} the fixture itself is worth in this "
        f"frame). Every pixel is read as the difference between a shot and "
        f"its opposite, so light that changes between the two shots is "
        f"counted as the fixture and the answer comes back confident and "
        f"wrong.",
        "Shade the window, point the phone so the window is out of frame, "
        "or wait until it is dark outside — then press Commission again. "
        "Nothing was written and no result was judged.",
    ]
    if signature and signature.get("present"):
        lines.append(
            f"The shots already taken say the same thing on their own: "
            f"{signature.get('out_of_range_pixels')} camera pixels decoded "
            f"confidently to positions this fixture does not have, which "
            f"only happens when two shots were of different scenes.")
    return " ".join(lines)


def capture_refusal(emitter_label: str, exc: BaseException) -> str:
    """One emitter's own failure, named with what it was measuring. An
    ownership loss is NOT routed here — that ends the run (MID_RUN_LOSS);
    this is for the fixture that stopped answering while its neighbours are
    still fine, which is why the run carries on past it.

    A SCONCE GETS THE MAINS CHECK FIRST (the Admiral's own order — see
    `witness.SCONCE_MAINS_FIRST_CHECK`): `light.dimmer_kitchen_sconce` is
    the kitchen sconces' mains supply and it is a switch, so at 0% both
    sconces are simply dead — indistinguishable from a dead controller or a
    lost network from anywhere inside this app, and an hour gone if it is
    not the first thing checked. FIRST is the whole point: a line buried
    under three paragraphs about networks is the hour this exists to save."""
    from spectra.services import witness
    said = (f"{emitter_label} could not be measured ({type(exc).__name__}: "
            f"{exc}). The rest of the run carried on — check that fixture is "
            f"powered and reachable, then map it again on its own.")
    return witness.sconce_diagnostic(
        said, sconce_involved=witness.mentions_sconce(emitter_label))


def unseen_note(emitter_label: str, pose_id: str = "", *,
                retried: bool = False) -> str:
    """A FACT, not a refusal and not a warning: this emitter ran and the
    camera saw none of its light from where the phone was standing.

    Found on his first real map (2026-08-31): 22 emitters ran, 14 footprints
    were stored, and the 8 that produced ~zero lit-minus-dark — far-side TV
    blocks, sconce spill outside the frame — simply vanished from the store.
    The physics was right; the record was silent. The wording is deliberately
    neutral: a second pose can see this emitter later, so nothing here says
    anything went wrong.

    `retried` distinguishes the two findings, and they are genuinely
    different: a plain unseen is one measurement, while a retried one has
    also had the leading alternative explanation — the previous emitter's
    fade bleeding into this one's dark reference — removed by a second
    capture with a much longer dark settle. Saying so is the difference
    between "we did not see it" and "we looked twice, properly"."""
    where = f" (pose {pose_id})" if pose_id else ""
    if retried:
        # The retry ALREADY ruled out the leading alternative explanation (a
        # neighbour's fade contaminating the dark reference), so this
        # sentence can say what the plain one only guessed at.
        return (f"No light seen from this pose{where}, retried with an "
                f"extended settle: {emitter_label} was measured twice, the "
                f"second time with the room left dark three times as long, "
                f"and landed at nothing both times. Its light really is "
                f"outside this shot — photograph the room from somewhere "
                f"that can see it, and this piece fills in.")
    return (f"No light seen from this pose{where}: {emitter_label} was lit "
            f"and the camera measured nothing from it. Its light is most "
            f"likely outside the frame — photograph the room from somewhere "
            f"that can see it, and this piece fills in.")


def one_piece_warning(carrier_id: str, pixels: int, block_pixels: int, *,
                      splittable: bool = True) -> str:
    """A map of ONE piece, said in his words, before the room goes dark.

    Found on his own first real run (2026-08-31): his TV wrap is configured
    as a SINGLE segment, so "segments for a strip" produced one emitter —
    the exact outcome the granularity feature exists to avoid, and one that
    looks like a successful map right up until a wave will not travel along
    it. "auto" now resolves that case to blocks (`emitters.
    resolve_granularity`); this sentence is for whenever a run still comes
    out as one piece — an explicit "Whole carrier", a one-segment strip he
    chose "Segments" for — because a warning about what a map CAN'T do
    belongs before the dark room, not after it.

    A WARNING, not a refusal: the map is real and worth keeping (a whole
    strip's footprint is exactly what a room-level dimmer wants). It only
    cannot show motion ALONG the strip."""
    if not splittable:
        return (f"{carrier_id} can only be measured as one piece, so this "
                f"map cannot show a wave travelling along it — it copies one "
                f"effect onto every segment, so a part of it cannot be lit "
                f"on its own.")
    pieces = max(1, int(pixels) // max(1, int(block_pixels)))
    return (f"{carrier_id} is being mapped as ONE piece, so this map cannot "
            f"show a wave travelling along it — every pixel of it dims "
            f"together. Choose Blocks to measure it in {pieces} pieces "
            f"instead ({pixels} pixels at {block_pixels} a block).")


# ── THE POSE FINGERPRINT ───────────────────────────────────────────────────
#
# A calibration claims that two runs weeks apart may be compared. That claim
# is only true while the camera has not moved, so before a re-run the
# fingerprint drives a handful of known emitters and asks whether their
# light still lands where it did (spectra/services/pose_fingerprint.py is
# the binding statement for what it can and cannot tell apart).
#
# THE CAPTAIN'S REQUIREMENT IS WHY THERE ARE FOUR WORDS AND NOT TWO, and it
# is worth stating in full because it is the whole design: "he rearranges
# his own house; a calibration refusing because he moved a chair is a system
# that expires for reasons he cannot see." So the answer must NAME which it
# believes changed, and must prefer saying it cannot tell over guessing.
#: The camera is where it was: every anchor's light landed where it did.
POSE_MATCH = "match"
#: Every anchor shifted, and they shifted TOGETHER — the signature only a
#: camera can produce, since nothing in the room can move every fixture's
#: image by the same vector at once.
POSE_CAMERA_MOVED = "camera_moved"
#: Some anchors moved and others stayed exactly put — the signature only the
#: ROOM can produce, since a camera that moved would have moved all of them.
POSE_ROOM_CHANGED = "room_changed"
#: Something changed and the evidence does not separate the two. THE DEFAULT
#: WHENEVER THE EVIDENCE IS THIN, by the captain's own ruling, and never a
#: coin toss dressed as an answer.
POSE_CANNOT_TELL = "cannot_tell"
#: No fingerprint has ever been taken for this calibration. ABSENCE IS A
#: READ: "we have never looked" is not "we looked and everything matched".
POSE_UNESTABLISHED = "unestablished"

#: THE ONE VERDICT THAT STOPS A RE-RUN, and only this one. The plan is
#: explicit that "a moved camera is a NAMED REFUSAL rather than silently
#: incomparable data"; the captain is equally explicit that a rearranged
#: room must not refuse. `cannot_tell` deliberately does NOT refuse either:
#: a fingerprint with thin anchors would otherwise refuse forever on any
#: change at all, which is precisely the system-that-expires he named. What
#: is withheld in those two cases is the COMPARABILITY CLAIM, not the
#: measurement — the run happens, and the record says what it may be
#: compared with. Same shape as `LEVER_REFUSING` above: refusing is reserved
#: for a measurement that says something is wrong.
POSE_REFUSING = (POSE_CAMERA_MOVED,)


def pose_verdict_sentence(judgement: dict) -> str:
    """ONE WORDING PER VERDICT, so the gate, the lineage entry and the page
    cannot describe the same measurement three ways — the same reason
    `lock_refusal` is a single string.

    Every one of these says what it means FOR COMPARABILITY, because that is
    the only thing a fingerprint is for. `judgement` is
    `pose_fingerprint.Judgement.as_dict()`."""
    verdict = str(judgement.get("verdict") or POSE_CANNOT_TELL)
    checked = int(judgement.get("checked") or 0)
    moved = int(judgement.get("moved") or 0)
    shift = float(judgement.get("common_shift") or 0.0)
    why = str(judgement.get("why") or "")
    if verdict == POSE_MATCH:
        return (f"The camera is where it was: all {checked} reference "
                f"fixture{'' if checked == 1 else 's'} still land their "
                f"light in the same place. This run may be compared with the "
                f"earlier ones.")
    if verdict == POSE_CAMERA_MOVED and judgement.get("identity_note"):
        # A DIFFERENT CAMERA, decided before any light was driven. Same
        # consequence and same remedy as a moved one, and a different
        # sentence, because "they all shifted together" would be a
        # description of a measurement this never took.
        return (f"THIS IS A DIFFERENT CAMERA: "
                f"{judgement['identity_note']}. A footprint is a difference "
                f"in one camera's own brightness scale and one camera's own "
                f"view, so nothing measured here would be comparable with "
                f"what this calibration already holds. Re-anchor the pose to "
                f"start a new comparable series with this camera.")
    if verdict == POSE_CAMERA_MOVED:
        return (f"THE CAMERA HAS MOVED. All {moved} reference fixtures "
                f"shifted in the frame together, by about "
                f"{shift * 100:.0f}% of the frame's width — nothing in the "
                f"room can do that to every fixture at once, so this is the "
                f"camera, not the room. Footprints taken from here would not "
                f"be comparable with the ones this calibration already "
                f"holds. Re-anchor the pose to start a new comparable "
                f"series, or put the camera back and try again.")
    if verdict == POSE_ROOM_CHANGED:
        return (f"THE ROOM HAS CHANGED, not the camera: {moved} of "
                f"{checked} reference fixtures read differently while the "
                f"others landed exactly where they did before — a camera "
                f"that had moved would have moved all of them. The run goes "
                f"ahead and its numbers are good, but they are numbers about "
                f"a changed room: compare them with the earlier ones knowing "
                f"that.")
    if verdict == POSE_UNESTABLISHED:
        return ("No pose has been recorded for this calibration yet, so "
                "there is nothing to compare against. This run establishes "
                "it — from here on, a moved camera is something this "
                "calibration can notice.")
    return (f"SOMETHING CHANGED AND THIS CANNOT TELL WHICH. "
            + (why + " " if why else "")
            + "The run goes ahead — a rearranged room is not a reason to "
              "refuse — but its numbers are not claimed to be comparable "
              "with the earlier ones. Re-anchor the pose if the camera is "
              "where you want it.")


def pose_not_discriminating(count: int, spread: float, *, min_count: int,
                            min_spread: float) -> str:
    """SAID AT ESTABLISHMENT, NOT AT A REFUSAL. A fingerprint anchored on too
    few fixtures, or on fixtures that all light one corner of the frame, can
    still tell that something changed — it can never say whether it was the
    camera or the room. He is told that when the pose is taken, so the
    weaker answer months later is a known property of this pose rather than
    a surprise."""
    if count < min_count:
        return (f"This pose is anchored on {count} reference "
                f"fixture{'' if count == 1 else 's'}, and telling a moved "
                f"camera from a changed room needs at least {min_count}: "
                f"with fewer, a shift that they all share and a shift each "
                f"made on its own look identical. It will still notice that "
                f"something changed — it will say it cannot tell which.")
    return (f"This pose's {count} reference fixtures all land their light "
            f"within {spread * 100:.0f}% of the frame's width of each other, "
            f"and telling a moved camera from a changed room needs at least "
            f"{min_spread * 100:.0f}%: fixtures lighting one part of the "
            f"frame move together whichever of the two happened. It will "
            f"still notice that something changed — it will say it cannot "
            f"tell which.")


def pose_no_anchors(reason: str = "") -> str:
    """A fingerprint that could not be taken at all — no carrier of this
    room produced light. Not a refusal of anything: it is the same
    `unseen_note` fact one level up, and the calibration simply has no pose
    yet."""
    return ("No pose could be recorded: nothing in this room lit up for the "
            "camera" + (f" ({reason})" if reason else "") + ". Check the "
            "room's carriers are rendering and that the camera can see at "
            "least one of them, then take the pose again.")


def pose_regime_changed(differences: list) -> str:
    """The OTHER half of the comparability claim. A footprint is
    `lit - dark` in a camera's own byte scale, so two pinned regimes are two
    scales — the pose can match perfectly and the numbers still not be
    comparable. Named separately from the pose verdict for exactly that
    reason: they fail independently and a merged sentence would hide which
    one did."""
    return ("This run used different camera settings from the ones this "
            "calibration records (" + "; ".join(differences) + "). Its "
            "numbers are real, but a footprint is a difference in the "
            "camera's own brightness scale, so a changed regime is a "
            "changed scale: they are not claimed to be comparable with the "
            "earlier runs.")


def calibration_engine_live() -> str:
    """THE SHOW ENGINE IS ANIMATING HIS ROOM — a calibration cannot run
    under it. Found 2026-09-23 (`data/kiosk-exposure-lever-no-response/
    report.md`, finding #2): the night window's ORDINARY handover called
    `engine.go_live()`, and ten seconds later the drift conductor's own leg
    lit the crystal and 17 Hue bulbs in the middle of the lever self-test's
    own dark/lit windows — a moving effect landing inside the exact
    difference this instrument computes."""
    return (
        "the show engine is live — it is animating this room right now, "
        "and a calibration's dark/lit windows would land in the middle of "
        "whatever it does next. Nothing was measured and nothing was "
        "written. Take the room quietly first — `night_take.take_room` / "
        "`POST /ownership/handover` with `{\"quiet\": true}` — which brings "
        "the stack up dark and never calls `engine.go_live()`, then run "
        "this calibration again.")


def calibration_no_room(room_id: str) -> str:
    return (f"This calibration was taken in a room that is no longer stored "
            f"({room_id}). Nothing was run. Its record and its lineage are "
            f"kept — a calibration is not deleted because its room was — but "
            f"it cannot run again until the room is back.")


def calibration_nothing_declared() -> str:
    return ("This calibration declares nothing to run yet. Edit its "
            "declaration to name the fixtures and the granularity it should "
            "measure, then run it — the pose and the camera settings it "
            "already holds are kept.")


def calibration_already_running(name: str) -> str:
    return (f"A capture queue is already running ({name}), and there is one "
            f"camera and one room. Nothing was started — wait for it, or "
            f"stop it, and run this calibration after.")


# ── AMENDING A CALIBRATION IN PART ─────────────────────────────────────────
#
# The plan's own §4: "amending a calibration = declaring a SUBSET (one
# fixture, one changed parameter) and re-running just it under the same pose
# fingerprint and pinned settings". The point of it is cheapness — he can
# change one fixture without spending an evening re-taking everything — and
# the price of cheapness is that a carrier can end up holding footprints
# from two different nights. `spectra/services/amendment.py` is the binding
# statement for when that is honest. Every sentence below names the two ways
# out, because a refusal that only says no turns a five-minute amendment
# back into the whole evening it was built to avoid.


def amendment_unknown_item(names: list, declared: list) -> str:
    """He named something this calibration does not declare. Refused rather
    than skipped: an amendment that quietly measured three of the four
    things he named would report success while leaving the fourth at last
    month's reading."""
    return (f"This calibration declares nothing called "
            f"{and_list(names)}. It declares "
            f"{and_list(declared) if declared else 'nothing at all'}. "
            f"Nothing was run — name one of those, or edit the declaration "
            f"first and then amend it.")


def amendment_nothing_named() -> str:
    return ("An amendment re-measures a NAMED part of a calibration, and "
            "this one named nothing. Name the item to re-run, or run the "
            "whole calibration.")


def amendment_scope_empty() -> str:
    return ("Nothing in this room matched what the amendment asked to "
            "re-measure, so there was nothing to photograph. Nothing was "
            "run and nothing was changed.")


def amendment_carrier_unresolved(missing: list, available: list) -> str:
    return (f"{and_list(missing)} is not something this run can light: the "
            f"carriers rendering in this room right now are "
            f"{and_list(available) if available else 'none'}. Nothing was "
            f"run — check the fixture is switched on and driving, then "
            f"amend again.")


def amendment_granularity_conflict(carrier_id: str, stray: list,
                                   granularity: str) -> str:
    """THE INVARIANT THAT MAKES MIXING SAFE AT ALL, one level below the
    comparability gate: a carrier carries footprints from exactly ONE
    granularity, or a room effect drives the same pixels twice and dims that
    fixture twice (`RoomMap.drop_carrier_footprints`). This fires when the
    footprints an amendment would LEAVE BEHIND are not ones this run's own
    plan would produce."""
    return (f"This amendment would leave {carrier_id} holding footprints "
            f"from two different granularities — it re-measures at "
            f"'{granularity}', and {and_list(stray)} was measured at "
            f"something else. Driving both would dim that fixture twice, so "
            f"nothing was run. Re-take the whole of {carrier_id} instead "
            f"(amend it with 'whole carrier'), or amend at the granularity "
            f"it already holds.")


def amendment_emitter_unresolved(missing: list, granularity: str,
                                 block_pixels: int) -> str:
    return (f"{and_list(missing)} is not something this run would produce "
            f"at '{granularity}' granularity"
            + (f" in blocks of {block_pixels} pixels"
               if granularity == 'block' else "")
            + ". A part's name comes from the granularity that produced it, "
              "so asking for a part of one shape at another shape's settings "
              "cannot resolve. Nothing was run — amend at the granularity "
              "the room already holds, or re-take the whole carrier.")


def lever_scope_unresolved(wanted: list, available: list, granularity: str,
                           block_pixels: int) -> str:
    """THE SELF-TEST FAILING CLOSED, and the whole reason it has a sentence
    of its own rather than reusing the unscoped "nothing to light" one.

    A scoped run's self-test must drive an emitter the run itself is about
    to map. When none of the run's scope resolves in the plan the self-test
    could light, the honest answer is that this check could not be made —
    NOT a verdict earned on some other emitter. Widening to the whole room's
    first emitter would drive fixtures the run never asked for AND make a
    confident claim about the wrong target, which is exactly the class of
    answer this instrument exists to refuse."""
    return (f"the self-test could not light anything this run is scoped to "
            f"— {and_list(wanted)} did not resolve at '{granularity}' "
            f"granularity"
            + (f" in blocks of {block_pixels} pixels"
               if granularity == 'block' else "")
            + (f" (this room can light {and_list(available)} right now)"
               if available else " (nothing of this room is rendering)")
            + ". The lever was NOT checked; it was not checked on something "
              "else either.")


def amendment_would_mix(carrier_id: str, reason: str, kept: int) -> str:
    """THE CORE HONESTY OF AMEND-IN-PART. Footprints of one carrier taken on
    two different nights sit side by side and are read together — by a room
    effect, by a diff, by his eye — so they are only comparable when the
    camera had not moved and the pinned regime was identical. When either
    half fails, mixing them would be a quiet lie, and the two honest answers
    are to re-take the whole carrier or not to run."""
    return (f"This amendment would leave {kept} footprint"
            f"{'' if kept == 1 else 's'} of {carrier_id} in place beside the "
            f"ones it re-measures, and those two readings are not comparable "
            f"with each other: {reason} A footprint is a difference in one "
            f"camera's own view and one camera's own brightness scale, so "
            f"mixing them would put two different scales on one fixture "
            f"where nothing downstream could tell. Nothing was run. Re-take "
            f"the whole of {carrier_id} (amend it with 'whole carrier'), or "
            f"put the camera back and re-anchor the pose first.")


def amendment_mixed_note(carriers: list) -> str:
    """SAID WHEN MIXING WAS ALLOWED, so it is never silent. The gate passed
    on a measurement (the pose matched, the regime was identical); a reader
    still deserves to know which carriers now hold work from more than one
    night."""
    return (f"{and_list(carriers)} now holds footprints from more than one "
            f"run of this calibration: the parts named here were re-measured "
            f"and the rest were kept. The camera had not moved and its "
            f"settings were identical, so the two readings are in the same "
            f"scale and may be read together.")


def and_list(items) -> str:
    """A human list. `mapping_refusals` composes sentences a person reads at
    breakfast, and "['a', 'b']" is not one. PUBLIC because a caller composing
    the variable half of one of these sentences (the carriers an amendment
    would mix) must render a list the same way the sentence around it
    does."""
    got = [str(i) for i in items if str(i)]
    if not got:
        return ""
    if len(got) == 1:
        return got[0]
    return ", ".join(got[:-1]) + f" and {got[-1]}"


# ── THE UNATTENDED PATH ────────────────────────────────────────────────────
#
# A capture run used to need a person at every step: open the page, grant
# the camera, wait for the lock, aim, press. The unattended client
# (spectra/capture_client/) and the queue runner
# (spectra/services/capture_queue.py) remove the middle of that, and they
# introduce conditions of their own. Each gets a sentence HERE, for the same
# reason every other one on this path does: a queue that runs while nobody
# is watching is read afterwards, from a log, by someone who was asleep —
# so "item 3 failed" is useless and the sentence has to carry the whole
# story on its own.

#: What refuses a run when nothing is holding a camera on the room. It names
#: BOTH ways in, because since the unattended client there are two, and a
#: sentence that names only the phone would send him to the wrong machine.
#: The words "no phone connected" are kept deliberately: they are what this
#: condition has always said, and the proofs that read it still read it.
NO_SESSION = (
    "no capture session — no phone connected and no capture client running. "
    "Open the Rooms page on a phone and start its camera, or start the "
    "unattended capture client on a machine that has one "
    "(python -m spectra.capture_client).")


def no_camera(detail: str, host: str = "") -> str:
    """The capture MACHINE has no usable camera — refused before a single
    frame, and before the room is asked to go dark for it.

    Reached from the client's own start-up and reported over the session, so
    it lands on the same surface every other refusal here does: the client
    connects and says what is wrong rather than dying silently on a laptop
    nobody is looking at. A run then refuses with the camera's own reason
    instead of the generic "not locked yet"."""
    where = f" on {host}" if host else ""
    return (f"the capture client{where} could not open a camera: {detail}. "
            f"Nothing was measured and nothing was written. Check the camera "
            f"is plugged in, that no other program is holding it, and that "
            f"this machine's user may read it, then start the client again.")


def session_lost(waited_s: float, *, ever_connected: bool) -> str:
    """The queue asked for a capture session and did not get one — either it
    never arrived, or it went away and did not come back inside the wait.

    A queue that stops here KEEPS everything it already measured; the
    sentence says so, because an unattended run that stopped half way is a
    real result and a discarded one is not."""
    if ever_connected:
        return (f"the capture session went away and did not come back within "
                f"{waited_s:.0f}s, so the rest of this queue was not run. "
                f"Everything measured before that is kept. Start the capture "
                f"client again and run the remaining items.")
    return (f"no capture session arrived within {waited_s:.0f}s, so nothing "
            f"in this queue was run and nothing was written. Start the "
            f"capture client on the machine with the camera, then start the "
            f"queue again.")


def queue_stopped(remaining: int) -> str:
    """Someone pressed Stop. Not a failure, and the count says exactly how
    much of the declared list never ran."""
    return (f"the capture queue was stopped, so {remaining} remaining "
            f"item{'' if remaining == 1 else 's'} did not run. Everything "
            f"measured before that is kept.")


def carrier_not_restored(ids: list) -> str:
    """A virtual this run's own capture activation took OFF THE AIR and
    could not put back — the 2026-09-06 defect's own sentence.

    It reads as its consequence, not as its mechanism: a virtual holding an
    effect with no render thread looks configured and correct everywhere,
    while every write to it lands on nothing and its fixture sits on
    whatever frame it stopped on. Naming the one-press way out matters here
    because a take-back re-activates the whole room cleanly, and nothing
    else he can reach does."""
    return (f"left OFF THE AIR after the capture (this run's own activation "
            f"displaced {'it' if len(ids) == 1 else 'them'}): "
            f"{and_list(ids)} — {'it holds' if len(ids) == 1 else 'they hold'} "
            f"an effect but {'runs' if len(ids) == 1 else 'run'} no render "
            f"thread, so writes land on nothing. Release the room and take "
            f"it back to bring everything up again.")


# ── THE BROWSER, DEMOTED BY NAME ───────────────────────────────────────────
#
# 2026-09-01 cost him an evening and settled this: a browser cannot hold a
# camera to a known state. Not "not yet" and not "not well" — three of the
# four failures are properties of the browser itself (his Brio exposes no
# gain through one at all; `getSettings()` echoes the request back instead
# of reporting the sensor, so commanded integration times a factor of twenty
# apart all read as agreed and none of them moved the light; and an auto
# mechanism the page cannot pin kept re-adapting underneath). Every one of
# those makes a NUMBER wrong while every surface above it reads healthy,
# which is the one failure mode this whole path is built to refuse.
#
# So a calibration-grade run refuses a browser session BY NAME, and the page
# keeps the job a browser is genuinely the right tool for: aiming.
# `spectra/services/capture_source.py` is the binding statement for what is
# demoted (the browser's STANDING as a calibration source) and what is not
# (the session transport, which the native client speaks too).

#: THE ONE COMMAND that turns a machine with a camera into a calibration
#: instrument. Named here, once, so the refusal, the no-session sentence and
#: the page cannot quote three different lines at him.
CLIENT_COMMAND = "python -m spectra.capture_client"

#: What each calibration-grade run is called in his own words, for the
#: sentence below. The machine words are `capture_runs.KIND_*`.
_ACTION_WORDS = {
    "map": "Mapping this room",
    "commission": "A commissioning pass",
    "exposure": "The exposure comparison",
    "fingerprint": "A pose check",
    "calibration": "Running a calibration",
    "queue": "An unattended capture queue",
}


def browser_not_calibration_grade(source: dict, *, action: str = "") -> str:
    """THE DEMOTION, said to him rather than implied by a dead button.

    THREE THINGS IN ORDER, and the order is the point: WHAT stopped, WHY in
    terms of his own camera rather than ours, and THE ONE NEXT STEP. A
    refusal that names only the rule sends him to argue with the rule; one
    that names the evening he already lived through sends him to the
    machine by the camera.

    IT IS NOT AN ERROR AND MUST NOT READ AS ONE. Nothing is broken, nothing
    was written, and the browser is still doing its job — the sentence says
    so, because a person who reads this as a fault goes looking for a fault.

    `source` is `capture_source.describe`'s row; `action` is the run's own
    kind word, or empty for the general case."""
    what = _ACTION_WORDS.get(action or "", "This measurement")
    ua = str(source.get("user_agent") or "").strip()
    which = f" ({ua[:60]})" if ua else ""
    # THE LAST CLAUSE IS ADDRESSED TO WHOEVER IS READING IT. A person at the
    # page is being told to press again; a person reading a queue log at
    # breakfast was never at a button, and telling them to press one would
    # be an instruction they cannot follow.
    again = ("then start it again"
             if action in ("queue", "calibration") else
             "then press this again from here: the page runs it, that "
             "machine measures it")
    return (
        f"{what} needs a camera held to a known state, and this session is a "
        f"browser{which}. A browser cannot hold one: it reaches no manual "
        f"gain control at all (your Brio exposes none through one), its "
        f"read-back repeats whatever was asked for rather than what the "
        f"sensor did (10ms, 60ms and 200ms were all accepted and the light "
        f"never changed), and its automatic exposure keeps re-adapting "
        f"underneath — which is what made the picture bright and then very "
        f"dark on its own. Every number a run took under that would be a "
        f"statement about the camera's mood. "
        f"Nothing was measured and nothing was written. "
        f"The page is still exactly right for AIMING — keep the preview up, "
        f"point the camera, calibrate the axis. To take the measurement, run "
        f"the capture client on the machine beside the camera "
        f"({CLIENT_COMMAND}, or leave its boot service running), {again}.")


def calibration_source_note(source: dict) -> str:
    """WHOSE CAMERA a run will use, when there IS one that can measure —
    the other half of the same honesty. A page that offers a Start button
    while two devices are in the room owes an answer to "which one is about
    to take the readings", and it is one line."""
    host = str(source.get("host") or "").strip() or "an unnamed machine"
    pose = str(source.get("pose_name") or "").strip()
    version = str(source.get("version") or "").strip()
    where = f" ({pose})" if pose else ""
    build = f", client {version}" if version else ""
    return (f"Measured by the capture client on {host}{where}{build}. "
            f"You press it here; that machine takes the readings.")


def pose_changed_note(previous: str, now: str) -> str:
    """A FACT, like `unseen_note` — not a refusal and not a warning about
    anything going wrong.

    The camera was REOPENED part-way through a queue (the client reopens it
    when the capture pipe dies, never for a plain WebSocket drop), so its
    exposure was re-locked and its byte scale is its own again. Footprints
    from either side of this line are each internally comparable and are NOT
    comparable across it. The queue says so rather than leaving a map that
    looks like one measurement and is two."""
    return (f"the camera was reopened during this queue (pose {previous} -> "
            f"{now}), so its exposure was locked again and its brightness "
            f"scale starts over. Footprints measured before this point and "
            f"after it are each comparable among themselves, but not with "
            f"each other — re-map anything you want to compare across it in "
            f"one pass.")
# ── THE NIGHT RUN ──────────────────────────────────────────────────────────
#
# Home Assistant pushes one event when his `Sleeping` helper has been on for
# thirty continuous minutes, and one the moment it goes off or he touches a
# light (spectra/services/night_run.py). Nobody is awake for any of it, so
# the same rule as the queue above applies twice over: the record IS the
# run, and a night that did not happen has to say why in a sentence a person
# reads at breakfast.


def night_not_owned(owner: str) -> str:
    """THE BOUNDARY, and it is the whole reason this seam is safe to give a
    key to: a start event arriving while SPECTRA does not hold the room is
    DECLINED. It does not take the room, ask for it, or queue itself behind
    a handover.

    The Admiral's word, embedded on the order: the night trigger gets NO
    room-take exception, ever — "it does not help itself to his room while
    he sleeps. That boundary is worth more than an occasional missed
    night." Taking the room back is a human act; a machine that could do it
    at 1am on a schedule is a machine that can wake him up.

    A DECLINE IS A NORMAL RECORDED OUTCOME, not an error, which is why this
    reads as a statement of fact rather than an apology or an instruction to
    go and fix something."""
    where = {
        "released": "released (his lights are Home Assistant's right now)",
        "spot-effects": "held by the older SpotFX process",
        "handing-over": "changing hands right now",
    }.get(owner, f"held by {owner!r}")
    return (f"The night run declined: Disco Lights does not hold the lights — "
            f"they are {where}. Nothing was measured, nothing was turned on "
            f"and nothing about the room was touched. This trigger never "
            f"takes the room; take it back on the ownership bar when you "
            f"want tonight's queue to run.")


NO_DECLARED_NIGHT_QUEUE = (
    "The night run declined: no night queue has been declared. Nothing was "
    "measured and nothing about the room was touched. Declare the list of "
    "runs you want the night to work through (PUT /api/night-run/queue, the "
    "same items the capture queue takes), and the next sleep window will "
    "run it.")


def night_already_running(run_id: str) -> str:
    """A second start event while a night is already in flight. Fire-and-
    forget from HA means a duplicate is entirely possible and is not a
    fault; it is also not a reason to start a second run over the top of the
    first."""
    return (f"The night run declined: night {run_id} is already running, so "
            f"this start event was recorded and otherwise ignored. Nothing "
            f"about the room was touched.")


#: The event name Home Assistant sends when his ~05:50 morning routine runs.
#: NOT a synonym for the others — see `night_ended_by_morning`.
MORNING_ROUTINE = "morning-routine"


#: A capture queue started OUTSIDE this seam — from the page or the command
#: line — is already holding the same room and the same camera. A night
#: started over the top of it would be two runs fighting; and stopping HIS
#: queue to run ours would be helping ourselves to more than the room. So
#: the night declines and leaves it alone. Recorded under the same machine
#: word as a duplicate start (`already_running`), because from the outside
#: they are the same fact: something is already using the room.
NIGHT_FOREIGN_QUEUE_RUNNING = (
    "The night run declined: a capture queue is already running (started "
    "outside this seam), so it was left alone. Nothing about the room was "
    "touched.")


def night_declaration_stale(label: str, window_end_label: str) -> str:
    """THE DECLARATION OUTLIVED ITS NIGHT (HOUS-292-1). A queue he declared
    covers only the FIRST sleep window after he declared it — this one has
    already passed it (`night_run.declaration_window`'s own math says so,
    before the instrument gate is even asked), so running it on a LATER
    night would run a queue he may no longer want, on an order he never
    renewed. Re-declaring is the deliberate way to run another night."""
    return (f"The night run declined: the declared queue "
            f"({label or 'untitled'!r}) was for the sleep window that ended "
            f"at {window_end_label} — that window has passed, so the "
            f"declaration is stale. Nothing was measured and nothing about "
            f"the room was touched. Declare it again when you want it to "
            f"run.")


def night_declaration_spent(label: str) -> str:
    """THE DECLARATION ALREADY HAD ITS TRY THIS WINDOW (HOUS-292-1). Inside
    the one window it covers, a declared order is spent once a night runs
    on it, or declines for a reason other than `not_owned` or
    `no_instrument` — both of which leave it unspent, since neither is a
    fact about the ORDER. A spent order does not get a second run in the
    same window; re-declaring covers the next one."""
    return (f"The night run declined: the declared queue "
            f"({label or 'untitled'!r}) already had its try this sleep "
            f"window — it ran, or declined for a reason that was not about "
            f"the room being unowned or the camera being absent. Nothing "
            f"was measured and nothing about the room was touched. Declare "
            f"it again if you want another try.")


def night_ended_by_morning() -> str:
    """AN ORDINARY ENDING, and the one place in this file where saying so
    plainly is the whole job.

    His Home Assistant morning routine starts around 05:50 every day and
    will end any overnight run whether or not this side had a dawn line of
    its own — it is what stopped SPECTRA at 05:50 on 2026-09-01 with nobody
    pressing anything. That is a PLANNED end, not an interruption and not a
    fault: a night that ran until his morning ran exactly as long as it was
    ever going to.

    IT IS DELIBERATELY A DIFFERENT SENTENCE AND A DIFFERENT RECORDED STATE
    from `night_aborted`. Waking up early and reaching for a light says
    something about the run (it disturbed him, or he needed the room);
    the morning arriving says nothing at all. Folding them together would
    make every ordinary night read as an incident, which is how a record
    stops being read."""
    return ("The night run ended with his morning routine, which is where "
            "every night ends: measuring stopped at the piece in flight, the "
            "room was handed straight back, and everything measured is kept. "
            "This is an ordinary ending, not an interruption.")


def night_will_not_fit(estimate_s: float, window_s: float,
                       planned_end: str) -> str:
    """THE HARD PLANNED END, refused BEFORE the room goes dark.

    His Home Assistant morning routine runs the flag at 05:30 house time and
    the BLINDS OPEN around 05:40 — daylight into the frame, which is a
    capture contaminant, not merely an interruption. So 05:30 is a bound, not
    a preference: a run that cannot finish before it must not start, and an
    item that cannot finish before it must not be started either.

    THE SHAPE OF THE ANSWER, `too_long_refusal`'s own discipline: name the
    cost, name the bound, hand the choice back. It never quietly drops items
    to make the night fit — WHICH runs happen is his declaration, and a
    surprising subset is a decision, not an error."""
    return (f"The night run declined: the declared queue needs about "
            f"{estimate_s / 60:.0f} minutes and there are only about "
            f"{max(0.0, window_s) / 60:.0f} left before {planned_end}, when "
            f"his morning routine runs and the blinds open — daylight in the "
            f"frame is a contaminant, so nothing is scheduled past it. "
            f"Nothing was measured and nothing about the room was touched. "
            f"Declare a shorter queue, or start it earlier.")


def night_item_will_not_fit(name: str, estimate_s: float, window_s: float,
                            planned_end: str, remaining: int) -> str:
    """One item that cannot finish before his morning. The queue stops here
    rather than starting something that would run into daylight; everything
    already measured is kept."""
    return (f"'{name}' needs about {estimate_s / 60:.0f} minutes and only "
            f"about {max(0.0, window_s) / 60:.0f} remain before "
            f"{planned_end} (his morning routine, and the blinds open just "
            f"after), so it was not started — nor were the "
            f"{max(0, remaining - 1)} item(s) after it. Everything measured "
            f"tonight is kept.")


def night_aborted(source: str) -> str:
    """A FACT, like `unseen_note` — not a refusal and not a failure.

    A touched house is his house: `Sleeping` went off, or he reached for a
    light. Everything measured so far is KEPT, which is what makes stopping
    the moment he stirs cheap enough to do without hesitating.

    The morning routine is NOT routed here — it has its own sentence and its
    own recorded state (`night_ended_by_morning`), because an ordinary
    ending and an interruption are different facts."""
    why = {
        "sleep-ended": "the sleep window ended",
        "light-touched": "a light was touched in the house",
    }.get(source, f"Home Assistant said so ({source})")
    return (f"The night run stopped because {why}. Measuring stopped at the "
            f"piece in flight, the room was handed straight back, and "
            f"everything measured up to that point is kept.")


# ── THE SELF-TAKING NIGHT ──────────────────────────────────────────────────
#
# The Admiral's overrule of the no-room-take boundary: sleep-triggered work
# must not require his room left in a special state. Everything below is
# behind `SPECTRA_NIGHT_SELF_TAKE` and unreachable in an unarmed deploy —
# where `night_not_owned` above is still the whole story, word for word.
# `spectra/services/night_take.py` is the binding statement.


def night_no_instrument(view: dict) -> str:
    """A ROOM MUST NEVER BE TAKEN FOR A NIGHT THAT CANNOT MEASURE — the seam's
    addendum 10, item 1, and it is a gate on every night rather than only a
    self-taking one: a night with no camera holds his room dark until his
    morning and refuses every item it was declared to run.

    IT CARRIES THE SESSION'S OWN SENTENCE rather than describing the camera
    a second time. `capture_runs.session_view()` already resolves which of
    the several things is wrong — nothing connected, connected but not
    locked, connected and saying it cannot work, or a browser that may aim
    but may not measure — through `mapping_refusals` and `capture_source`'s
    own functions. Composing a rival description here is how two surfaces
    start telling him different stories about one camera."""
    own = (view.get("calibration_refusal") or view.get("unable")
           or view.get("refusal") or "")
    if not own:
        if not view.get("present"):
            own = NO_SESSION
        elif not view.get("locked"):
            own = ("the camera is connected but not held to a known "
                   "exposure, so nothing it measures is comparable")
        else:
            own = "the camera cannot be used for a measurement right now"
    return (f"The night run declined: nothing can measure tonight — {own} "
            f"Nothing was measured, nothing was turned on, and the room was "
            f"neither taken nor touched. Bring the capture client up and the "
            f"next sleep window will run the declared queue.")


def night_take_not_released(owner: str) -> str:
    """The take is only ever attempted on a RELEASED room, and this is the
    sentence for the window between the preflight and the start closing on
    it — he took the room back himself, or something else moved the record.
    Displacing a live writer while he sleeps is not what he asked for."""
    return (f"The night run declined: the room stopped being free between "
            f"the preflight and the start — it now reads {owner!r}, and this "
            f"seam only ever takes a released room. Nothing was taken and "
            f"nothing about the room was touched.")


def night_stopped_during_the_take(source: str = "") -> str:
    """HE GOT UP WHILE WE WERE TAKING IT. The stop arrived after the gates
    passed and before there was a night to stop, in the seconds the
    handover itself takes — a window that only exists because the night now
    takes the room. A touched house is his house, so the room goes straight
    back and the night never starts.

    It NAMES which stop it was, on `night_aborted`'s own reasoning: his
    morning routine arriving is an ordinary ending and says nothing about
    the run, where a touched light says he needed the room. Calling both a
    touched house would be a small lie in the one record he reads at
    breakfast."""
    why = {
        MORNING_ROUTINE: "his morning routine ran",
        "sleep-ended": "the sleep window ended",
        "light-touched": "a light was touched in the house",
    }.get(source, f"Home Assistant said stop ({source or 'no reason given'})")
    return (f"The night run stopped before it started: {why} while Disco Lights "
            f"was still taking the room, so the room went straight back and "
            f"nothing was measured. It is released again — the state it was "
            f"found in.")


def night_sconces_did_not_come_up(fixtures: dict,
                                  ping_detail: str = "") -> str:
    """THE FIXTURES NEVER ANSWERED after River was asked to open the window,
    so the night declines rather than measuring a dark room for four hours.

    THE MAINS CHECK GOES FIRST, by the Admiral's own order — at 0% both
    sconces are simply dead and it looks exactly like a dead controller or a
    lost network, and a line buried under three paragraphs about DHCP is the
    hour that rule exists to save. What follows it is what SPECTRA actually
    did and actually measured: River was ASKED (with her own answer quoted,
    because "she never answered" and "she answered 200 and nothing came up"
    send somebody to two different places), and each fixture was then looked
    for BY IDENTITY, not merely at the address it used to live at, so a new
    DHCP lease has already been ruled out before this sentence is written."""
    from spectra.services import witness
    missing = fixtures.get("missing") or []
    names = and_list([str(m.get("name") or m.get("id") or "?")
                      for m in missing]) or "the run's fixtures"
    watched = len(fixtures.get("watched") or [])
    budget = float(fixtures.get("budget_s") or 0.0)
    said = (f"The night run declined: {names} never answered after the "
            f"window was opened ({len(missing)} of {watched} fixture(s), "
            f"{budget:.0f}s). Nothing was taken and nothing about the room "
            f"was touched — a room taken with a dark sconce measures the "
            f"dark and calls it a map, so this refuses instead. Each one "
            f"was looked for by its own hardware identity as well as its "
            f"stored address, so a new DHCP lease is already ruled out.")
    if ping_detail:
        said += f" River's own answer to the window: {ping_detail}"
    # THE HONEST RULE, not a blanket prefix: at 0% both sconces are dead, so
    # a mains failure always puts a sconce in this list. Leading with the
    # mains check when the only missing fixture is the TV backlight would
    # point the reader at a switch that has nothing to do with it.
    return witness.sconce_diagnostic(
        said, sconce_involved=witness.mentions_sconce(names))


def night_take_failed(exc: BaseException) -> str:
    """The quiet take itself did not land. `handover.run_handover` lands
    single-owner on every failure path, so the room is back at `released`
    already — which is exactly the state he left it in, and exactly the
    status quo of a night that simply did not run."""
    return (f"The night run declined: Disco Lights could not take the room "
            f"({type(exc).__name__}: {exc}). The take is all-or-nothing, so "
            f"the room is exactly as it was — released, with nothing "
            f"holding it and nothing lit by this attempt.")


def night_took_the_room(*, partial: bool = False) -> str:
    """THE TAKE, ANNOUNCED — half of the Admiral's Order 22 read for a
    sleeping house (River's refinement 1): he is told when the room is taken
    AND when it is given back, both, and neither may wake him. So this is a
    durable record and a status field, never a sound and never a push."""
    line = ("Disco Lights took the room for tonight's declared run. It came up "
            "DARK — every fixture held black from its first frame, the show "
            "left switched off — and it goes back to released the moment "
            "the night ends, however it ends.")
    if partial:
        line += (" Some lights could not be brought up and are named in the "
                 "activation report; every other one is held.")
    return line


def night_gave_back_the_room(why: str, *, verified: bool,
                             problems: list) -> str:
    """THE OTHER HALF OF ORDER 22, and it is written for a person reading it
    at breakfast rather than for a log."""
    because = {
        "finished": "the declared queue finished",
        "aborted": "the night was stopped",
        "morning-routine": "his morning routine ended it",
        "crash-recovery": ("Disco Lights restarted while it was still holding "
                           "the room"),
    }.get(why, why)
    line = (f"Disco Lights gave the room back because {because}. It is released "
            f"again — the state it was found in — so nothing here is "
            f"writing to it.")
    if not verified:
        line += (" THE GIVE-BACK COULD NOT BE CONFIRMED: "
                 + "; ".join(str(p) for p in problems or []) +
                 ". The record says released regardless, but something may "
                 "still be lit — check it.")
    return line


def night_gave_back_already(owner: str) -> str:
    """Nothing of ours is holding his room any more. Said plainly rather
    than releasing over the top of whatever has it now."""
    return (f"The room did not need giving back: the ownership record "
            f"already reads {owner!r}, so nothing this night took is still "
            f"holding it. Nothing was released and nothing was touched.")


def _duration(seconds: float) -> str:
    """A plain span, where `_ago` below is a span with a direction. Both are
    small on purpose: a sentence a person reads at breakfast should not carry
    a float."""
    seconds = max(0.0, float(seconds))
    if seconds < 90:
        return f"{seconds:.0f} seconds"
    if seconds < 5400:
        return f"{seconds / 60:.0f} minutes"
    return f"{seconds / 3600:.1f} hours"


NIGHT_NOTHING_TO_GIVE_BACK = (
    "This night never took the room, so there is nothing to give back — "
    "Disco Lights already held the lights when the start arrived and whose they "
    "are afterwards is not this seam's to change.")


def night_crashed_mid_run(run_id: str, held_for_s: float) -> str:
    """FAILED BY CRASH — the named item DJ addendum 11 owed River.

    A crash skips every state transition, so the disk record sits at
    `running` forever, no terminal state is re-posted for the house's own
    re-dark to catch, and (since the self-taking build) the ownership record
    still says SPECTRA holds a room nobody asked it to. The cold start finds
    it, says this, gives the room back and re-posts — and the recorded STATE
    stays `failed`, an ending the house's `active` boolean already covers,
    because inventing a new state word for a frozen contract is how a seam
    breaks quietly."""
    return (f"The night run stopped because Disco Lights restarted while it was "
            f"still running — a crash, a kill or a deploy; from here they "
            f"look the same. Night {run_id or '?'} had been holding the room "
            f"for {_duration(held_for_s)} and the room has been given "
            f"straight back. Anything it measured before the "
            f"restart is kept in its own store.")


def night_crashed_mid_run_no_take(run_id: str, held_for_s: float) -> str:
    """FAILED BY CRASH, on a night that ran on a room SPECTRA already held —
    `night_crashed_mid_run`'s sibling for the night that never took
    anything. Said separately rather than reused: that sentence's "the room
    has been given straight back" is a claim about a give-back this night
    never owed, and a cold start that stamped it here never gave anything
    back — SPECTRA's ownership of this room is not this seam's to have
    changed on the way out."""
    return (f"The night run stopped because Disco Lights restarted while it was "
            f"still running — a crash, a kill or a deploy; from here they "
            f"look the same. Night {run_id or '?'} had been running for "
            f"{_duration(held_for_s)} on a room Disco Lights already held; this "
            f"night took no room, so none was given back. Anything it "
            f"measured before the restart is kept in its own store.")


def night_redarken_failed(exc: BaseException) -> str:
    """THE QUIET REDARKEN DID NOT LAND (HOUS-319-1) — `night_held_dark.darken`
    tries to resume the live show before returning this, so the room should
    be exactly as the night found it: held, live, driving."""
    return (f"The night run declined: Disco Lights could not put the held room's "
            f"show on paper for the capture ({type(exc).__name__}: {exc}). "
            f"The room was given back to its live show rather than left "
            f"stranded dark; nothing here was measured.")


def night_redarken_carrier_driven_elsewhere(carrier: str) -> str:
    """ITEM 2 OF HOUS-372-3: the declared items name a light whose own
    active driver is a DIFFERENT, out-of-scope carrier (a `tv-mapper`
    streaming to the kitchen sconces, say) — the night refuses rather than
    widen the scope to that carrier's own, larger footprint. The room is
    untouched: this fires before `engine.go_dark()`, before anything is
    swapped to black."""
    return (f"The night run declined: the declared fixtures are driven by "
            f"{carrier!r}, which is outside this night's own scope, so "
            f"Disco Lights cannot darken them without also darkening everything "
            f"else {carrier!r} drives. Name {carrier!r} itself to calibrate "
            f"them. Nothing here was touched.")


def night_stopped_during_the_redarken(source: str = "") -> str:
    """HE GOT UP WHILE WE WERE DARKENING IT — the redarken's own version of
    `night_stopped_during_the_take`, for a room that was never released:
    SPECTRA already held it before the night started, so there is no
    ownership to hand back, only the live show to resume. Saying "released
    again — the state it was found in" here (the take's own sentence) would
    be false on both counts: SPECTRA was never taking the room, and the
    room does not become released.

    It NAMES which stop it was, on `night_aborted`'s own reasoning, exactly
    as the take's version does."""
    why = {
        MORNING_ROUTINE: "his morning routine ran",
        "sleep-ended": "the sleep window ended",
        "light-touched": "a light was touched in the house",
    }.get(source, f"Home Assistant said stop ({source or 'no reason given'})")
    return (f"The night run stopped before it started: {why} while Disco Lights "
            f"was still putting the held room's show on paper for the "
            f"capture, so the room went straight back to driving the "
            f"house's current mode and nothing was measured. Disco Lights never "
            f"released it — it stays exactly as it was found: held, live, "
            f"driving.")


def night_redarkened_the_room() -> str:
    """THE REDARKEN, ANNOUNCED — the same read Order 22 gives the self-take,
    for a room that was never released. Never sent to River: she was never
    told a take was starting, because none was."""
    return ("Disco Lights kept the room it already holds and put the show on "
            "paper for tonight's declared run: the engine stopped writing "
            "to the real fixtures and every one of them came up held "
            "black, exactly as a self-taken night's quiet take does. It "
            "goes back to driving the house's current mode the moment the "
            "night ends, however it ends — Disco Lights never released it.")


def night_redarken_restored(why: str, *, verified: bool) -> str:
    """THE OTHER HALF — written for breakfast, `night_gave_back_the_room`'s
    own shape for a room that was never given up in the first place."""
    because = {
        "finished": "the declared queue finished",
        "aborted": "the night was stopped",
        "morning-routine": "his morning routine ended it",
        "crash-recovery": ("Disco Lights restarted while it was still holding "
                           "the room"),
    }.get(why, why)
    line = (f"Disco Lights put the held room back on its live show because "
            f"{because}. It is driving the house's current mode again — it "
            f"was never released, so there is nothing to give back, only "
            f"the show to resume.")
    if not verified:
        line += (" THE RESUME COULD NOT BE CONFIRMED — see the resume's own "
                 "log for what gap it found. The record says Disco Lights owns "
                 "the room regardless, because it never stopped.")
    return line


def night_redarken_crashed(run_id: str, held_for_s: float) -> str:
    """FAILED BY CRASH, the redarken's own version of `night_crashed_mid_run`
    — but the room itself needs no rescue here: ownership was never touched,
    so the cold start's own ordinary `resume_own_room()` call brings the
    show back a few lines after this runs. This sentence is the night's
    record, not an instruction to anything."""
    return (f"The night run stopped because Disco Lights restarted while it was "
            f"still running — a crash, a kill or a deploy; from here they "
            f"look the same. Night {run_id or '?'} had put the held room's "
            f"show on paper for {_duration(held_for_s)}; the room was never "
            f"released, so the cold start's ordinary resume brings the show "
            f"back driving the house's current mode. Anything measured "
            f"before the restart is kept in its own store.")


def amendment_landed_unapplied(names: list, measured: int, why: str) -> str:
    """A PARTIAL AMENDMENT LANDS UNAPPLIED — the Admiral's ruling, and the
    one sentence that has to be right at breakfast.

    An amendment that is cut short has measured SOME of what it named. Left
    to apply itself per emitter, the carrier it touched would hold neither
    the old calibration nor the new one but a mixture assembled by WHERE THE
    CLOCK FELL — and he could not know which parts of his room run on which
    measurement. So what it took is recorded and the live map is put back
    exactly as it was: nothing changes until it runs to completion or he
    says so.

    NOT A FAILURE, and worded as the plain fact it is. The measurements are
    real and they are in the lineage; what is withheld is applying a half
    of a thing to his room."""
    return (f"This amendment was cut short before it finished "
            f"{and_list(names) if names else 'what it named'}, so nothing "
            f"was applied to the room map — it is back exactly as it was. "
            f"{why} It measured {measured} emitter"
            f"{'' if measured == 1 else 's'} and those readings are kept in "
            f"this calibration's lineage, where they can be compared. A "
            f"half-measured fixture would leave that carrier holding neither "
            f"the old calibration nor the new one, assembled by wherever the "
            f"run happened to stop, so it applies when it finishes and not "
            f"before. Run the amendment again when the room is free.")


# ── A CALIBRATION AS THE NIGHT'S DECLARED QUEUE ────────────────────────────
#
# The night declaration may name a CALIBRATION instead of a bare item list
# (spectra/services/night_calibration.py). Everything below is a fact the
# morning read has to carry: nobody was awake, so a night that named a
# calibration and did not measure it has to say why in a sentence a person
# reads at breakfast.


def night_calibration_missing(cal_id: str) -> str:
    """The declaration names a calibration that is no longer stored. A
    decline, exactly like a declaration that no longer parses: nothing about
    the room is touched."""
    return (f"The night run declined: it is declared to run calibration "
            f"{cal_id}, and there is no such calibration stored any more. "
            f"Nothing was measured and nothing about the room was touched. "
            f"Declare a calibration that exists, or declare a plain item "
            f"list instead.")


def night_calibration_ambiguous() -> str:
    return ("A night declaration names EITHER a calibration to run OR a "
            "plain list of items, never both — two declarations in one file "
            "is a question nobody would be awake to answer. Name one.")


def night_calibration_refused(name: str, mode: str, detail: str) -> str:
    """THE NIGHT RAN AND THE CALIBRATION REFUSED. Distinct from a decline
    (which never started) and from a failure (an unexpected error): the seam
    worked, the boundary held, and the calibration's own gate said no. Its
    own sentence is carried verbatim — this only says whose it is."""
    return (f"The night run held the room and {mode} '{name}' refused: "
            f"{detail}")


def night_calibration_ran(name: str, mode: str, summary: str) -> str:
    return f"The night ran {mode} '{name}': {summary}"


# ── the camera host's own presence, which is a READ and not a silence ──────
#
# ABSENCE IS A READ (the standing standard). "No capture session" already
# refuses a run by name, but it says nothing about WHICH machine is missing
# — and a camera host that has been off for three days and one that was
# unplugged four minutes ago produce exactly the same silence. These say
# what is known: the machine, its placement in his own words, the build it
# was running, and when it was last there. `spectra/services/
# capture_health.py` is where the record lives.

def client_never_seen() -> str:
    """No capture client has EVER connected to this SPECTRA. Different from
    "one is missing": there is nothing to be missing yet, and the answer is
    an installation, not a diagnosis."""
    return ("No capture client has ever connected to this Disco Lights, so there "
            "is no camera host to be missing. Install one on the machine "
            "with the camera (scripts/install_capture_client.sh) or run it "
            "by hand (python -m spectra.capture_client).")


def client_absent(host: str, *, pose_name: str = "", version: str = "",
                  absent_for_s: float = 0.0, last_seen: str = "") -> str:
    """A capture client SPECTRA has seen before is not here now — said as a
    fact with its own evidence, so "is the camera machine dead?" is a read
    rather than an inference from a missing row.

    It is never a refusal on its own: the run's refusal is `NO_SESSION`,
    which this stands beside. This one names the machine so somebody knows
    which plug to look at."""
    where = f" ({pose_name})" if pose_name else ""
    build = f" running {version}" if version else ""
    when = f" at {last_seen}" if last_seen else ""
    return (f"The capture client on {host or 'an unnamed machine'}{where}"
            f"{build} is NOT connected. It was last here "
            f"{_ago(absent_for_s)}{when}. Nothing is wrong with Disco Lights: "
            f"either that machine is off, its service is not running, or it "
            f"cannot reach this address.")


def client_present(host: str, *, pose_name: str = "", version: str = "",
                   browser: bool = False) -> str:
    """The plain positive, so a surface reads the same shape either way and
    a reader never has to tell "connected" from "we did not check".

    IT NAMES WHICH KIND OF CLIENT since the browser's demotion. Calling a
    browser page "the capture client" was harmless while both could measure
    and is not harmless now: the two words are exactly what a reader must
    tell apart to know whether a run can go, and a status line that calls
    one the other is the ambiguity this build exists to remove."""
    where = f" ({pose_name})" if pose_name else ""
    build = f" running {version}" if version else ""
    who = ("A browser session on" if browser else "The capture client on")
    tail = (" — first-class for aiming, and not a calibration source"
            if browser else "")
    return (f"{who} {host or 'an unnamed machine'}{where}{build} is "
            f"connected{tail}.")


def client_impaired(host: str, reason: str, *, pose_name: str = "",
                    version: str = "", browser: bool = False) -> str:
    """CONNECTED, AND SAYING IT CANNOT DO THE JOB — the sentence that stops
    a reachable-but-broken client from reading exactly like a healthy one.

    The client already connects when it has no camera, cannot lock, or
    failed its lever self-test, precisely so its reason lands on a surface
    instead of dying on a laptop nobody is watching. Until this existed,
    `camera_host` then said the same word — "connected" — that it says for a
    machine doing its job perfectly, and a reader went looking elsewhere.

    IT CARRIES THE CLIENT'S OWN REASON VERBATIM and composes none of its
    own: whichever of the three conditions it is, the sentence a person
    needs was already written by whoever detected it. This one only says
    WHICH MACHINE it came from, and that the machine is present."""
    where = f" ({pose_name})" if pose_name else ""
    build = f" running {version}" if version else ""
    who = ("A browser session on" if browser else "The capture client on")
    return (f"{who} {host or 'an unnamed machine'}{where}{build} IS "
            f"connected but cannot do the job: {reason} Nothing is wrong "
            f"with the connection — this machine is reachable and reporting, "
            f"so fix what it names and it clears on its own.")


def _ago(seconds: float) -> str:
    seconds = max(0.0, float(seconds))
    if seconds < 90:
        return f"{seconds:.0f}s ago"
    if seconds < 5400:
        return f"{seconds / 60:.0f} minutes ago"
    if seconds < 172800:
        return f"{seconds / 3600:.1f} hours ago"
    return f"{seconds / 86400:.1f} days ago"
