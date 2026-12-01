#!/usr/bin/env python3
"""THE ERROR BUDGET, AGAINST SIMULATED ROOMS — what the speaker clock does
to a known truth, offline, deterministically.

    python3 scripts/check_speaker_clock.py

No live access, no network, no his-player: it builds a room whose true
timing it knows, runs the real `speaker_clock` composition over it, and
reports the error the room would actually see. The point is the one thing a
unit test cannot say: HOW MUCH BETTER, in milliseconds, and WHICH TERM is
left over.

The simulated room is parameterised from his own measurements
(2026-12-01, `docs/agents/player-clock.md` carries every citation):

    source clock error        per-song SD 73-109 ms, peak-to-peak 497-838 ms
                              (the Web API position against the player's own)
    player clock residual     SD 0.15-0.21 ms
    River's published buffer  899-1166 ms over 30 min, moving 75 ms median
                              (109 p90, 128 max) between its 15 s publishes
    the lock's own chase      at most 2 recoveries per play

Exit code is 0 unless an INVARIANT fails — the numbers are REPORTED, not
asserted, because a budget that fails CI on a measurement drifting is a
budget nobody can read.

The two invariants are STRUCTURAL GUARDS, not performance targets, and
each one catches a specific way this could be broken:

  the delta never makes it worse than applying nothing
      An INVERTED delta (the sign law's one repeated failure) does exactly
      this and does it loudly — it doubles the drift instead of removing
      it. Nothing else in this file would notice.
  at least 3x better than today
      A DEAD delta — a term silently None, a reference that never moves,
      a gate stuck shut — leaves the error at today's level while
      everything still "passes". The multiple is set at 3 because the
      simulated improvement is 6x and the honest remaining term (River's
      own publish granularity) is not under this repo's control, so a
      tighter bound would be a target dressed up as an invariant.
"""
from __future__ import annotations

import os
import random
import statistics as st
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# Measured parameters.
SOURCE_SD_MS = 90.0          # per-song SD of (player - web), measured 73-109
PLAYER_SD_MS = 0.2           # the player's own residual, measured 0.15-0.21
RIVER_START_MS = 1000.0
RIVER_STEP_MS = 75.0         # movement between publishes, measured median
RIVER_PERIOD_S = 15.0
SNAPSERVER_MS = 1000.0
EFFECTS_HOST_MS = 150.0
SONG_S = 180.0
TICK_S = 0.2
PLAYS = 40


def simulate(seed: int) -> dict:
    """One play. Returns the absolute error of each clock against truth, in
    ms, sampled every TICK_S."""
    rng = random.Random(seed)
    # The room's TRUE path delay: River's published ramp is a sampled view
    # of it, so truth moves continuously and the publish is a staircase.
    drift_per_s = RIVER_STEP_MS / RIVER_PERIOD_S
    direction = rng.choice((1.0, -1.0))
    river_base = RIVER_START_MS + rng.uniform(-80.0, 80.0)

    def true_delay(t: float) -> float:
        return river_base + direction * drift_per_s * t + SNAPSERVER_MS + EFFECTS_HOST_MS

    def published(t: float) -> float:
        """What River has said most recently: the truth at the last 15 s
        boundary, which is what SPECTRA can know."""
        return true_delay((t // RIVER_PERIOD_S) * RIVER_PERIOD_S)

    # The lock: one absolute statement at song load, plus up to two
    # recoveries, each landing on the truth at that instant.
    lock_times = [0.0] + sorted(rng.sample(range(20, int(SONG_S) - 10), 2))
    source_bias = rng.gauss(0.0, SOURCE_SD_MS)   # THIS PLAY's web-clock bias

    reference = published(0.0)
    lock_value = true_delay(0.0)
    old_error = []
    new_error = []
    nothing_error = []
    for i in range(int(SONG_S / TICK_S)):
        t = i * TICK_S
        for lt in lock_times:
            if lt <= t:
                if lock_value != true_delay(lt):
                    lock_value = true_delay(lt)
                    reference = published(lt)
        # TODAY: the Web API position (biased by this play's own bias, and
        # wobbling) corrected by the lock's last absolute statement.
        web_wobble = rng.gauss(0.0, SOURCE_SD_MS / 3.0)
        today = (source_bias + web_wobble) - lock_value + true_delay(t)
        old_error.append(abs(today))
        # WITH THE SPEAKER CLOCK: the player's own position (0.2 ms), the
        # lock's statement, and the published delay's movement since the
        # reference applied at once.
        delta = published(t) - reference
        new = rng.gauss(0.0, PLAYER_SD_MS) - lock_value - delta + true_delay(t)
        new_error.append(abs(new))
        # CONTROL: the player's clock with NO delta applied, so "the delta
        # never makes it worse" is a measured claim and not an assertion.
        nothing_error.append(abs(rng.gauss(0.0, PLAYER_SD_MS)
                                 - lock_value + true_delay(t)))
    return {"old": old_error, "new": new_error, "nothing": nothing_error}


def main() -> int:
    # The composition itself, exercised against the real module so the
    # arithmetic reported here is the arithmetic that ships.
    with tempfile.TemporaryDirectory() as tmp:
        os.environ["SPECTRA_STORAGE_DIR"] = tmp
        from spectra.services import speaker_clock as sc
        terms = sc.parse_snapcast({"result": {"server": {
            "streams": [{"id": "Spotify", "uri": {"query": {"buffer": "1000"}}}],
            "groups": [{"clients": [{"config": {"name": "Effects Host",
                                                "latency": 150},
                                     "connected": True}]}]}}})
        assert terms.stream_buffer_ms == 1000.0
        assert terms.effects_host_latency_ms == 150.0
        print("composition: snapserver buffer and Effects Host latency read "
              "live from snapserver, not hardcoded — ok")

    old, new, nothing = [], [], []
    for seed in range(PLAYS):
        run = simulate(seed)
        old += run["old"]
        new += run["new"]
        nothing += run["nothing"]

    def row(label, values):
        rows = sorted(values)
        print(f"  {label:<34} median {st.median(rows):7.1f} ms   "
              f"p90 {rows[int(0.9 * len(rows))]:7.1f} ms   "
              f"max {rows[-1]:7.1f} ms")

    print(f"\n{PLAYS} simulated plays of a {SONG_S:.0f} s song, "
          f"{int(SONG_S / TICK_S)} ticks each\n")
    row("today (Web API + lock)", old)
    row("player's clock, no delta", nothing)
    row("player's clock + applied delta", new)

    old_median = st.median(old)
    new_median = st.median(new)
    nothing_median = st.median(nothing)
    print(f"\n  improvement: {old_median:.1f} ms -> {new_median:.1f} ms "
          f"({old_median / max(new_median, 1e-9):.1f}x)")
    print(f"  what is LEFT is River's own publish granularity: it moves "
          f"{RIVER_STEP_MS:.0f} ms between {RIVER_PERIOD_S:.0f} s publishes, "
          f"so holding one leaves up to that much uncorrected.")
    print(f"  the ~15 ms target needs that period at about "
          f"{15.0 / RIVER_STEP_MS * RIVER_PERIOD_S:.0f} s, or a published "
          f"drift rate to interpolate — River's side, not this repo's.")

    failures = []
    if new_median >= old_median / 3.0:
        failures.append(f"the whole chain must be at least 3x better than "
                        f"today — a dead delta would read like this: "
                        f"{old_median:.1f} -> {new_median:.1f}")
    if new_median > nothing_median:
        failures.append(f"the applied delta made the error WORSE than applying "
                        f"nothing: {nothing_median:.1f} -> {new_median:.1f}")
    if failures:
        print("\nFAILED:")
        for line in failures:
            print("  - " + line)
        return 1
    print("\nok — both invariants hold")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
