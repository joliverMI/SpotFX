"""THE ONE-TIME CALIBRATION — the Admiral's plan, item 4: "One-time
calibration against the existing sync check while music plays, then the
audio match only confirms."

WHAT IT MEASURES, AND THE GUARANTEE IT BUYS
--------------------------------------------
Two numbers, both measured while his music plays, neither guessed:

  `source_bias_ms`            the mean of (the player's own position) minus
                              (the Web API position SPECTRA uses today).
                              The Web API number is biased EARLY by about
                              one HTTP hop — `progress_ms` is measured at
                              Spotify's server and stamped AFTER the
                              response came back (`api/spotify_client.py`'s
                              `t_fetched`). Subtracting this bias back out
                              is what makes substituting a better clock
                              neutral instead of a silent shift.
  `reference_path_delay_ms`   the mean composed delay from that position to
                              his ears during the window. The applied
                              correction is a DELTA from it, so it is the
                              zero point of everything
                              `spectra/services/speaker_clock.py` applies.

THE GUARANTEE IS ARITHMETIC, NOT A HOPE. With those two stored:

    today : effective = web_position + shape_offset
    new   : position  = player_position - source_bias + shape_offset
                        - (total - reference)

and at calibration time `total == reference` and
`source_bias == mean(player_position - web_position)`, so the two are the
SAME NUMBER. The day his switch goes on, the room does not move; what is
gained is the precision (0.19-0.51 ms residual instead of extrapolating a
5 s poll) and the song boundary (within 50 ms instead of 1.6-24 s later —
both measured on his own box, 2026-12-01).

**That is also why no new /avsync run is required to go live.** His room's
absolute alignment already lives in `av_sync_lead_ms` (57 ms on his box),
measured against today's clock; the new clock equals today's clock at
calibration, so the alignment carries over untouched. The current value and
the latest stored /avsync measurement are RECORDED in the calibration as
its provenance — so the lineage of the room's alignment is on the record —
but nothing here reads, proposes or writes `av_sync_lead_ms`. That setting
is the /avsync Apply button's alone (`spectra/services/av_sync_lead.py`).

REFUSAL IS THE NORMAL OUTCOME OF A BAD WINDOW, AND IT IS NAMED
---------------------------------------------------------------
A run returns `ok=False` with its own reason and stores NOTHING as a usable
calibration (the `av_sync_lead.proposal()` discipline: a refused
measurement never becomes a guess). The reasons:

    no_music            nothing was playing on the target player
    not_enough_samples  fewer than MIN_SAMPLES eligible samples
    too_short           the window did not actually run long enough
    bias_unstable       the source bias wandered more than MAX_BIAS_SD_MS,
                        which means one of the two clocks was not steady
                        and their difference is not a constant to store
    delay_unstable      the composed delay moved more than
                        MAX_DELAY_SPREAD_MS during the window, so there is
                        no single reference to anchor on (an epoch change
                        mid-window does exactly this)

An eligible sample requires every gate
`spectra/services/speaker_clock.py` applies for the clock itself EXCEPT the
apply switch and the calibration: the player fresh, the right device, and
the player's `mpris:trackid` matching the track the Web API named. A
calibration taken across a song boundary would measure the boundary, not
the bias.

NOTHING HERE DRIVES HIS PLAYER. The run observes whatever is already
playing and refuses when nothing is.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import logging
import statistics
import time
from typing import Any, Callable, Optional

from spectra.services import player_clock, speaker_clock
from spectra.services.speaker_clock import Calibration

logger = logging.getLogger(__name__)

#: The window. Two minutes at 2 Hz is 240 samples — enough that the bias's
#: own standard error is a fraction of a millisecond, short enough that he
#: is not asked to hold a song still.
DEFAULT_SECONDS = 120.0
SAMPLE_PERIOD_S = 0.5

MIN_SAMPLES = 60
MIN_SECONDS = 20.0

#: How much the source bias may wander and still be one number. The two
#: clocks are the same clock plus a transport hop; a hop's jitter is tens
#: of ms, and anything past this means something else is moving.
MAX_BIAS_SD_MS = 250.0

#: How much the composed delay may move across the window and still have a
#: single reference. River's own measured peak-to-peak inside one song is
#: 141 ms (p90 180); this is deliberately wider than that and far narrower
#: than an epoch change (up to 853 ms), so a drain mid-window refuses
#: rather than anchoring the reference halfway through it.
MAX_DELAY_SPREAD_MS = 400.0


def _now_iso(at_ms: int) -> str:
    return dt.datetime.fromtimestamp(at_ms / 1000.0,
                                     tz=dt.timezone.utc).isoformat()


def sample_once(bridge_obj: Any = None, now: Optional[float] = None) -> dict:
    """One observation, or a refusal naming the gate that shut.

    Deliberately built on `speaker_clock.compose()` so the calibration can
    never be taken through a different set of gates from the clock it is
    calibrating — the two would then disagree about what "eligible" means,
    and the stored bias would be measured under conditions the clock never
    runs in."""
    if bridge_obj is None:
        from spectra.services.engine import bridge as live_bridge
        bridge_obj = live_bridge
    # record=False: this is an OBSERVER. The show's own tick owns when the
    # reference moves, and a calibration that re-based it while measuring
    # would be measuring its own footprints.
    composed = speaker_clock.compose(bridge_obj, now, record=False)
    web_position = bridge_obj.track_position_ms()
    player_position = player_clock.position_ms(now)
    out: dict = {
        "eligible": False,
        "reason": composed.reason,
        "player_position_ms": player_position,
        "web_position_ms": web_position,
        "total_ms": composed.terms.total_ms,
        "shape_offset_ms": composed.shape_offset_ms,
        "sink_latency_ms": composed.terms.sink_latency_ms,
        "uri": bridge_obj.track_uri(),
    }
    # `off` and `uncalibrated` are the apply switch and the stored
    # calibration — neither is a reason a MEASUREMENT cannot be taken, and
    # refusing on them would make the first calibration impossible.
    gate_ok = composed.reason in (speaker_clock.REASON_OK,
                                  speaker_clock.REASON_OFF,
                                  speaker_clock.REASON_UNCALIBRATED)
    if not gate_ok:
        return out
    if player_position is None:
        # Named separately from the Web API's own absence: one means the
        # player's clock is not reaching us, the other means SpotFX has not
        # told the bridge about a song yet, and a refusal that cannot tell
        # him which is not worth printing.
        out["reason"] = speaker_clock.REASON_NO_PLAYER
        return out
    if web_position is None:
        out["reason"] = "no_web_position"
        return out
    if composed.terms.total_ms is None:
        out["reason"] = speaker_clock.REASON_NO_TERMS
        return out
    if player_clock.is_playing() is not True:
        out["reason"] = "not_playing"
        return out
    # The device and track gates are compose()'s, but `off`/`uncalibrated`
    # return BEFORE them, so they are checked here for those two cases.
    if not composed.player_device_name or not composed.device_name or \
            composed.device_name.strip().lower() != \
            composed.player_device_name.strip().lower():
        out["reason"] = speaker_clock.REASON_OFF_DEVICE
        return out
    if not composed.track_id or composed.track_id != composed.bridge_track_id:
        out["reason"] = speaker_clock.REASON_TRACK_MISMATCH
        return out
    out["eligible"] = True
    out["reason"] = ""
    out["bias_ms"] = float(player_position) - float(web_position)
    return out


def evaluate(samples: list, seconds: float, at_ms: Optional[int] = None,
             provenance: Optional[dict] = None) -> Calibration:
    """The acceptance rules, as a PURE function of the samples — so every
    refusal and every accepted number is testable without a clock, a bridge
    or his music."""
    stamp = int(time.time() * 1000) if at_ms is None else int(at_ms)
    eligible = [s for s in samples if s.get("eligible")]
    base = Calibration(ok=False, at_ms=stamp, at_iso=_now_iso(stamp),
                       samples=len(eligible), seconds=round(seconds, 1))
    prov = dict(provenance or {})
    lead = prov.get("av_sync_lead_ms")
    base.av_sync_lead_ms = int(lead) if isinstance(lead, (int, float)) else None
    if eligible:
        base.track_uri = str(eligible[-1].get("uri") or "")
        offsets = [s.get("shape_offset_ms") for s in eligible
                   if s.get("shape_offset_ms") is not None]
        base.lock_offset_ms = int(offsets[-1]) if offsets else None
        sinks = [float(s["sink_latency_ms"]) for s in eligible
                 if s.get("sink_latency_ms") is not None]
        base.sink_latency_mean_ms = (round(statistics.fmean(sinks), 1)
                                     if sinks else None)
    if not eligible:
        # Name the gate that shut most often, so a refusal tells him what to
        # change rather than only that it failed.
        reasons = [s.get("reason") or "unknown" for s in samples]
        common = max(set(reasons), key=reasons.count) if reasons else "no_music"
        base.reason = "no_music" if common in ("no_music", "not_playing",
                                               "unknown", "") else common
        base.statement = (f"No usable moment in {base.seconds:.0f} s — "
                          f"{common}. Play a song on the player on this box "
                          "and run it again.")
        return base
    if seconds < MIN_SECONDS:
        base.reason = "too_short"
        base.statement = (f"The window ran {base.seconds:.0f} s, under the "
                          f"{MIN_SECONDS:.0f} s minimum.")
        return base
    if len(eligible) < MIN_SAMPLES:
        base.reason = "not_enough_samples"
        base.statement = (f"Only {len(eligible)} usable samples, under the "
                          f"{MIN_SAMPLES} minimum — the music stopped or the "
                          "player's clock kept dropping out.")
        return base
    biases = [float(s["bias_ms"]) for s in eligible]
    totals = [float(s["total_ms"]) for s in eligible]
    bias_sd = statistics.pstdev(biases) if len(biases) > 1 else 0.0
    spread = max(totals) - min(totals)
    base.source_bias_ms = round(statistics.fmean(biases), 1)
    base.source_bias_sd_ms = round(bias_sd, 1)
    base.reference_path_delay_ms = round(statistics.fmean(totals), 1)
    base.path_delay_spread_ms = round(spread, 1)
    if bias_sd > MAX_BIAS_SD_MS:
        base.reason = "bias_unstable"
        base.source_bias_ms = None
        base.statement = (f"The two clocks' difference wandered by "
                          f"{bias_sd:.0f} ms (limit {MAX_BIAS_SD_MS:.0f}) — "
                          "that is not one number to store. Try again on a "
                          "steadier stretch of music.")
        return base
    if spread > MAX_DELAY_SPREAD_MS:
        base.reason = "delay_unstable"
        base.reference_path_delay_ms = None
        base.statement = (f"The sound's delay moved {spread:.0f} ms during "
                          f"the window (limit {MAX_DELAY_SPREAD_MS:.0f}) — "
                          "there is no single reference to anchor on. Try "
                          "again once it has settled.")
        return base
    base.ok = True
    base.reason = ""
    base.statement = (
        f"Calibrated on {len(eligible)} samples over {base.seconds:.0f} s. "
        f"The player's clock reads {base.source_bias_ms:+.0f} ms against "
        f"Spotify's web position (steady to {base.source_bias_sd_ms:.0f} ms), "
        f"and his sound is {base.reference_path_delay_ms:.0f} ms behind that "
        f"clock. Nothing about where the lights fire changes until the "
        f"measured delays move away from this reference.")
    return base


async def run(seconds: float = DEFAULT_SECONDS, bridge_obj: Any = None,
              sleep: Optional[Callable] = None,
              clock: Optional[Callable[[], float]] = None,
              store_path: Any = None) -> Calibration:
    """Take one calibration and store it. Returns the record either way; a
    refusal is stored under `last_refusal` and never replaces his applied
    calibration.

    `sleep`/`clock` are the injectable seams: a test drives the whole
    window in no time at all."""
    nap = sleep or asyncio.sleep
    tick = clock or time.monotonic
    started = tick()
    samples: list = []
    deadline = started + max(0.0, float(seconds))
    while tick() < deadline:
        try:
            samples.append(sample_once(bridge_obj))
        except Exception as exc:
            samples.append({"eligible": False,
                            "reason": f"error: {type(exc).__name__}: {exc}"[:120]})
        await nap(SAMPLE_PERIOD_S)
    elapsed = tick() - started
    record = evaluate(samples, elapsed, provenance=_provenance())
    try:
        speaker_clock.save_calibration(record, store_path)
    except Exception:
        logger.exception("speaker clock: calibration not stored")
    return record


def _provenance() -> dict:
    """His room's own alignment, recorded beside the calibration so the
    lineage is on the record. READ ONLY — nothing here writes or proposes
    `av_sync_lead_ms`."""
    out: dict = {}
    try:
        from spectra.services import av_sync_lead
        out["av_sync_lead_ms"] = av_sync_lead.current_lead_ms()
    except Exception:
        out["av_sync_lead_ms"] = None
    return out
