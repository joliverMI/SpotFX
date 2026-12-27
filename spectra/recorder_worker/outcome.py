"""WHAT THE PACKAGE SAID, IN THE RECORDER'S OWN WORDS — the one place
VLAD's `reason_code` becomes a sentence a person can act on, and the one
place the page's confidence figure is computed.

PURE AND STDLIB ONLY, because BOTH processes import it: the worker child
(to write `result.json`) and the live SPECTRA process (to read one back
and to word a failure the worker never got to write, such as a timeout).
Nothing here imports `vlad_capture_avsync`, numpy, or anything of
SPECTRA's at all: the worker child must be able to word its own result
without the live process's service graph.

THE MAPPING IS THE PRODUCT (the plan's §6). VLAD's codes are stable and
ours are the page's; `PACKAGE_REASONS` joins them. Two joins matter more
than the rest:

  * `bad_arguments` (exit 64) is NEVER shown as "could not sync this
    clip". It means the recorder asked the tool for something wrong —
    our bug, not his clip (VLAD's answer 12, and why exit 2 now means
    only the clip).
  * `out_of_sync` and `not_checked` are the two outcomes where a file
    WAS written and must not be delivered. The package already moves its
    outputs into place only after they pass, so there is nothing to
    delete — but the distinction he reads is "measured and wrong" versus
    "could not be measured", and those are different sentences.

THE CONFIDENCE FIGURE (§5.4, VLAD's answer 9). The headline is
`worst_residual_ms` — the worst of the finished clip's start, middle and
end — and NOT `residual_ms`, because the end of a clip can be out while
the whole reads well. It is rounded UP to 5 ms so the number is never
understated, and it is worded exactly one way: "the clean sound matches
your phone's own sound to within N ms". Never as the lights or the
picture being within N ms — the check compares sound with sound, and the
phone's own picture-to-sound offset is not measured by anything here.

The measurement's own spread (`confidence_ms`) is reported BESIDE the
headline rather than added into it, so the number the page shows is the
figure VLAD named and nothing else. The evidence for that choice is on
record: the 2026-12-01 file whose clean sound was 987 ms late reported a
spread of 0.03 ms, and the light calibration reported 9 ms of agreement
on the same file. A tight spread is not evidence of a right answer.

THE FAILURE TABLE IS AT THE BOTTOM OF THIS FILE, not in
`spectra/services/recorder_jobs.py` where wave 1 wrote it, for one
reason: the worker child writes the SENTENCE into its own `result.json`,
so a person who finds a job directory later reads words and not a code,
and the child must not import the live process's service graph to get
them. `recorder_jobs` re-exports every name, so the API and the page
still read them from there.
"""
from __future__ import annotations

import math
import time
from typing import Any, Optional

#: The shape of `result.json`. Wave 2's page reads this; bump it if a
#: field changes meaning, never when one is added.
RESULT_VERSION = 1

#: THE JOB'S STEPS, in order, with the words the page shows. Defined here
#: because BOTH sides need them and neither owns them.
#:
#: There are three, not the plan's four, and the reason is worth the line:
#: VLAD's package does the matching, the writing and the checking inside
#: ONE `produce` call and reports no progress of its own (its gap 7). A
#: fourth label would be a step the page could watch stand still, so
#: `producing` is one step named for everything it actually covers.
JOB_STEPS = (
    ("reading", "Reading the video"),
    ("producing", "Matching the phone's sound, writing the video and checking it"),
    ("finishing", "Putting the finished video where you can download it"),
)
STEP_LABELS = dict(JOB_STEPS)

#: What the page shows before the child has reported anything at all.
QUEUED_STEP = "queued"
QUEUED_LABEL = "Starting"


def step_label(step: str) -> str:
    if step == QUEUED_STEP:
        return QUEUED_LABEL
    return STEP_LABELS.get(step, step)


#: VLAD's stable `reason_code` (interface 0.2.0, `codes.py`) -> the
#: recorder's own code in `REASONS` below.
PACKAGE_REASONS: dict[str, str] = {
    "no_clear_match": "weak",
    "ambiguous_match": "ambiguous",
    "parts_disagree": "unstable",
    "recording_too_short": "overlap",
    "too_little_sound": "too_little_sound",
    "silent_mic": "silent_mic",
    "silent_recording": "silent_recording",
    "no_mic_track": "no_audio_stream",
    "no_picture": "no_video_stream",
    "lights_disagree": "lights_disagree",
    "lights_inconclusive": "lights_inconclusive",
    "withdrawn": "package_withdrawn",
    "not_checked": "verify_refused",
    "out_of_sync": "verify_failed",
    "bad_file": "bad_file",
    "output_exists": "output_exists",
    "bad_arguments": "bad_arguments",
    "input_missing": "input_missing",
    "tool_failed": "tools_failed",
    "internal_error": "package_crashed",
}

#: A clip shorter than this is outside what VLAD's provisional pass mark
#: was measured on, and the page says so in its own line rather than
#: quietly reporting the same confidence (interface 0.2.0, "Inputs").
PROVISIONAL_ABOVE_S = 20.0

#: The headline figure is rounded UP to this, so it is never understated
#: (the plan's §5.4).
ROUND_UP_TO_MS = 5.0


def recorder_reason(package_code: Optional[str]) -> str:
    """VLAD's code -> ours. An unknown code keeps its own name, so the
    page still shows a sentence (`sentence()`'s own fallback) and
    the job's log still carries the word VLAD used."""
    if not package_code:
        return ""
    return PACKAGE_REASONS.get(package_code, f"package_{package_code}")


def _finite(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def worst_residual_ms(package: dict) -> Optional[float]:
    """The worst `worst_residual_ms` of every file the package checked
    (the master AND the share copy), keeping its sign — negative means
    the clean sound is late. `None` when nothing was measured."""
    worst: Optional[float] = None
    for entry in (package.get("check") or {}).values():
        if not isinstance(entry, dict):
            continue
        value = _finite(entry.get("worst_residual_ms"))
        if value is None:
            value = _finite(entry.get("residual_ms"))
        if value is None:
            continue
        if worst is None or abs(value) > abs(worst):
            worst = value
    return worst


def spread_ms(package: dict) -> Optional[float]:
    """The largest measurement spread the checks reported — how tightly
    the parts of the clip agreed. Reported beside the headline, never
    folded into it."""
    widest: Optional[float] = None
    for entry in (package.get("check") or {}).values():
        if not isinstance(entry, dict):
            continue
        value = _finite(entry.get("confidence_ms"))
        if value is None:
            continue
        if widest is None or value > widest:
            widest = value
    return widest


def within_ms(package: dict) -> Optional[float]:
    """THE PAGE'S FIGURE: `|worst_residual_ms|` rounded UP to 5 ms."""
    worst = worst_residual_ms(package)
    if worst is None:
        return None
    return max(ROUND_UP_TO_MS,
               math.ceil(abs(worst) / ROUND_UP_TO_MS) * ROUND_UP_TO_MS)


def numbers(package: dict) -> dict:
    """Every number the page or the job's log may want, named once. Kept
    on a FAILED result too: "the finished sound is 990 ms out" is the
    most useful thing a refusal can say."""
    return {
        "within_ms": within_ms(package),
        "worst_residual_ms": worst_residual_ms(package),
        "spread_ms": spread_ms(package),
        "strength": _finite(package.get("peak_over_rival")),
        "offset_s": _finite(package.get("offset_s")),
        "drift_ppm": _finite(package.get("drift_ppm")),
        "verdict": package.get("verdict"),
        "package_reason_code": package.get("reason_code"),
        "package_message": package.get("message"),
        "lights": ((package.get("lights") or {}).get("status")
                   if isinstance(package.get("lights"), dict) else None),
    }


def short_clip_note(clip_s: Optional[float]) -> Optional[str]:
    """The extra line a clip below VLAD's measured range earns."""
    value = _finite(clip_s)
    if value is None or value >= PROVISIONAL_ABOVE_S:
        return None
    return (f"This clip is {value:.0f} seconds long. The pass mark the match "
            f"is held to was measured on clips of "
            f"{PROVISIONAL_ABOVE_S:.0f} seconds and longer, so a short clip's "
            f"result is less certain than its number looks.")


def drift_note(drift_ppm: Optional[float]) -> Optional[str]:
    """Said only when a drift was actually fitted and corrected."""
    value = _finite(drift_ppm)
    if value is None or abs(value) < 0.05:
        return None
    return (f"The phone's clock ran {abs(value):.1f} ppm "
            f"{'fast' if value > 0 else 'slow'} against the house recording, "
            f"and that was corrected.")


# ── the words (the plan's §6) ───────────────────────────────────────────────
#
# THE FAILURE TABLE LIVES HERE, not in `spectra/services/recorder_jobs.py`,
# for one reason: the worker child writes the sentence into its own
# `result.json`, so a person who finds a job directory later reads words
# and not a code — and the child must not have to import the live
# process's service graph to get them. `recorder_jobs` re-exports every
# name below, so the API and the page still read them from there.

#: The plan's §6 table: reason code → the sentence the page shows.
REASONS: dict[str, str] = {
    "weak": ("Could not sync this clip: the phone's sound did not match the "
             "house recording clearly enough. The room may have been too "
             "quiet or the phone too far from the speakers."),
    "ambiguous": ("Could not sync this clip: the music repeats too evenly to "
                  "tell one place from another. A clip with a vocal or a "
                  "change in the song works better."),
    "unstable": ("Could not sync this clip: different parts of the clip "
                 "disagree about where they belong. Was the phone's "
                 "recording paused or cut?"),
    "overlap": ("Could not sync this clip: the house recording does not cover "
                "the whole video. Start recording before you film and stop "
                "after."),
    "verify_failed": ("Synced video failed its check: the finished sound is "
                      "off by more than the allowed amount. It has not been "
                      "kept."),
    "too_little_sound": ("Could not sync this clip: there is less than two "
                         "seconds of sound to compare. Film with the phone's "
                         "sound on, in the room the music is playing in."),
    "silent_mic": ("Could not sync this clip: the phone's own sound track is "
                   "completely silent. Check the phone was not muted or its "
                   "microphone covered, and film again."),
    "silent_recording": ("Could not sync this clip: the house recording is "
                         "completely silent, so there is nothing in it to "
                         "match the clip against."),
    "bad_file": ("The synced video came out in the wrong shape, so it has not "
                 "been kept. The uploaded file is kept — try running it "
                 "again."),
    "lights_disagree": ("Could not sync this clip: the house's light log puts "
                        "it somewhere else entirely. This recorder does not "
                        "use the lights, so this should not happen — ask "
                        "VLAD."),
    "lights_inconclusive": ("The lights could not confirm where this clip "
                            "belongs. This recorder does not use the lights, "
                            "so this should not happen — ask VLAD."),
    "package_withdrawn": ("The recorder asked the sync tool for something it "
                          "no longer does. Nothing was changed; ask VLAD."),
    "package_crashed": ("The sync tool stopped with an error of its own. The "
                        "uploaded file is kept; the job's log has what it "
                        "said, for VLAD."),
    "bad_arguments": ("The recorder asked the sync tool for something it "
                      "could not understand, so nothing was synced and "
                      "nothing was changed. This is the recorder's own fault, "
                      "not the clip's; ask VLAD."),
    "input_missing": ("One of the two files this job needs is no longer on "
                      "disk. It may have been pruned to stay inside the disk "
                      "budget."),
    "output_exists": ("A file from an earlier attempt was still in the way, "
                      "so nothing was changed. Run the job again."),
    "recording_running": ("This recording is still running. Press Stop first "
                          "— the whole recording is what the clip is "
                          "matched against."),
    "recording_gone": ("This recording's sound file is no longer on disk, so "
                       "there is nothing to match the clip against."),
    "worker_unavailable": ("The recorder could not start its own worker "
                           "process, so nothing was synced. The uploaded file "
                           "is kept; ask VLAD."),
    "worker_crashed": ("The recorder's worker stopped without saying why. The "
                       "uploaded file is kept; the job's log has what it "
                       "printed."),
    "verify_refused": ("The check could not confirm this video, so it has not "
                       "been delivered."),
    "no_audio_stream": ("This video has no sound track from the phone, so "
                        "there is nothing to match. Record with sound on."),
    "no_video_stream": ("This file has no picture, so there is nothing to sync "
                        "sound to. Upload the video your phone's camera app "
                        "recorded."),
    "too_short": ("This clip is too short to match. Film at least ten "
                  "seconds, and twenty is better."),
    "bad_format": ("This is not a video file the recorder can read. Upload the "
                   "file your phone's camera app recorded."),
    "recording_interrupted": ("This recording stopped early. Clips filmed "
                              "inside the recorded part can still be synced."),
    "house_silent": ("The house was silent for most of this recording; a clip "
                     "filmed then cannot be synced."),
    "package_missing": ("The sync package is not installed on serenity. "
                        "Nothing was changed; ask VLAD."),
    "tools_missing": ("The video tools are not installed on serenity, so this "
                      "file could not be read. The uploaded file is kept; ask "
                      "VLAD."),
    "tools_failed": ("The video tools failed. The uploaded file is kept; try "
                     "again or try another clip."),
    "timed_out": ("This took too long and was stopped. The uploaded file is "
                  "kept; try again or try another clip."),
    "interrupted": ("This job stopped when Disco Lights restarted. The uploaded "
                    "file is kept — run it again."),
    "disk_budget": ("Recordings are over their disk budget and the oldest "
                    "could not be removed; free space or raise the budget in "
                    "Settings."),
    "too_large": ("This file is larger than the recorder's upload limit. "
                  "Raise the limit in Settings or upload a shorter clip."),
    "upload_failed": ("The upload did not finish, so nothing was kept. Try "
                      "again."),
}

_FALLBACK = ("Could not sync this clip, and the reason was not one the "
             "recorder has words for yet. The uploaded file is kept; the "
             "job's own log has the detail.")


def sentence(reason_code: Optional[str], detail: Optional[str] = None) -> str:
    """The one lookup. An unknown code STILL gets a sentence — a blank
    failure card is the one outcome nobody can act on."""
    text = REASONS.get(reason_code or "", _FALLBACK)
    if detail:
        return f"{text} ({detail})"
    return text


def confidence_sentence(result: dict) -> Optional[str]:
    """ONE LINE A PERSON CAN ACT ON (§5.4), worded as VLAD asked on
    2026-12-07: THE CLEAN SOUND MATCHES YOUR PHONE'S OWN SOUND TO WITHIN
    N MS. Not "the offset is N ms", which says nothing about how well it
    is known, and never the flash calibration's own confidence figure —
    that reported 9.3 ms on the clip that turned out to be 0.99 s wrong.

    `within_ms` is computed by the worker from the package's own JSON as
    |`worst_residual_ms`| — the worst of the finished clip's start,
    middle and end, which is the figure VLAD named (his answer 9: the end
    of a clip can be out while the whole reads well) — rounded UP to
    5 ms so it is never understated. The measurement's own spread is
    reported BESIDE it (`spread_ms`), not added into it, so the number
    shown here is that figure and nothing else
    (`spectra/recorder_worker/outcome.py`). This function only words
    it."""
    within = (result or {}).get("within_ms")
    if not isinstance(within, (int, float)):
        return None
    return (f"The clean sound matches your phone's own sound to within "
            f"{within:g} ms, checked.")


def strength_sentence(result: dict) -> Optional[str]:
    """How much better the match was than its nearest rival (§5.4) — the
    figure that would have caught the 0.99 s-wrong clip."""
    strength = (result or {}).get("strength")
    if not isinstance(strength, (int, float)):
        return None
    return (f"The match was {strength:.1f}x stronger than its nearest rival.")


def failure_result(reason_code: str, *, detail: Optional[str] = None,
                   step: Optional[str] = None,
                   now_wall_s: Optional[float] = None) -> dict:
    """`reason` is THE SENTENCE and nothing else — the technical `detail`
    stays its own field, for the job's log and for VLAD. Folding the two
    together is how a card that was written for a person ends up with a
    parenthesised exception on the end of it."""
    return {
        "ok": False,
        "result_version": RESULT_VERSION,
        "reason_code": reason_code,
        "reason": sentence(reason_code),
        "detail": detail,
        "step": step,
        "files": {},
        "finished_wall_s": time.time() if now_wall_s is None else now_wall_s,
    }
