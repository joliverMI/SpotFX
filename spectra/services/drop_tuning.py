"""THE DETECTOR'S TUNABLES, in one place — retuned from HIS OWN EDITS.

WHY. The drop detector (spectra/services/drop_detector.py) is a hand-written
rule set ported from the drop-detection plan's testbed, and until now every
number in it was a module constant chosen on four songs. By 2026-11-29 his
drop store held 261 overrides on 79 songs: a real labelled set of what the
rules get wrong. The Admiral approved retuning the rules from it
(2026-11-29, proposal 1: "Retune the detection rules from his edits, plus
genre defaults — including a genre 'no charge' default"), with the retune
proved on HELD-OUT edited songs before it went anywhere (proposal 4), and
applied only to songs he has NOT edited.

This module holds those numbers as ONE frozen `Tuning` value so that:

  * `BASELINE` reproduces the rules EXACTLY as they shipped — every default
    here is the constant it replaced, so a baseline run is bit-identical to
    the old detector and the side-by-side comparison is honest;
  * `TUNED` is what ships, and every field that differs from `BASELINE`
    carries the measurement that chose it (scripts/check_drop_training.py,
    data/drop-training/report.md);
  * a sweep can try a value without editing the detector.

WHAT HIS EDITS SAID (counts from the live store on 2026-11-29; the shapes
of the signals are the drop-edits inventory's section 4,
/home/javi/fleet-spotfx/data/drop-edits-inventory/report.md):

  THE LULL IS LATE. 43 lull moves, 34 of them EARLIER, median -1.53 beats.
  The rule `tail` places the lull where the bass measures quiet; he places
  it at the last real hit. `lull_ring_beats` widens the window in which the
  lull snaps BACK to that hit's own onset, which moves the lull earlier
  exactly on the sequences where a hit rings on — and leaves a clean short
  break where it already was.

  THE CHARGE IS THE WEAKEST PART, and on reggaeton / Latin trap he often
  wants none: charge off on 39 of 114 confirmed Latin sequences that had
  one (34%) against 6 of 58 elsewhere (10%). `no_charge_genres` names those
  genres and `no_charge_score_floor` is the BAR a build must clear there
  before a charge is placed at all — the genre "no charge" default, as a
  raised bar rather than a blanket switch-off, because he still KEEPS the
  charge on two thirds of Latin sequences and a blanket default would be
  wrong on every one of those. At `float("inf")` it IS a blanket default;
  the value that ships is the one that scored best on held-out songs.

  THE PRE-DROP WANTS ~0.85 s. 43 placed by hand: spike median lead 790 ms,
  vocal-intro median 887 ms, while the rules return either ~300 ms or
  2.5-4.7 s. Both rules rank candidates without looking at the lead at all
  (the spike takes the biggest jump, the intro the earliest onset), which
  is where the long leads come from. `predrop_lead_target_ms` adds a
  preference for a lead near his own, weighted by
  `predrop_lead_width_ms`; `None` keeps the shipped ranking.

  THE DROP MOMENT IS RIGHT — only 12 of 233 overrides moved it, 9 of those
  under two beats. Nothing here touches drop placement, deliberately.

WHAT IS NOT HERE. The two tier thresholds and the energy floor are HIS ROOM
SETTINGS (`drop_confident_score`, `drop_suggested_score`, `drop_floor`),
tuned by eye on the test bed and folded into each detection's stamp — a
retune does not get to move his settings, so they stay parameters of
`detect()` and not fields of this value.

A GENRE comes from the song's own metadata (spectra/services/
song_genres.py), never from the audio.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Optional

# ── the shipped constants these fields replace (drop_detector / predrop) ───

LULL_SHORT_BEATS = 1.25
LULL_RING_BEATS = 3.0
LULL_BLOB_BACK_BEATS = 4.0
CHARGE_BACK_MIN_BEATS = 5.5
CHARGE_BACK_MAX_BEATS = 16.5
CHARGE_DEFAULT_BEATS = 10.0
CHARGE_SCORE_FLOOR = 0.06


@dataclass(frozen=True)
class Tuning:
    """One complete setting of the detector's tunables. Frozen: a sweep
    makes a new one with `with_(...)`, nothing mutates the shipped value."""

    name: str = "baseline"

    # ── the lull (drop_detector.place_lull) ────────────────────────────
    lull_short_beats: float = LULL_SHORT_BEATS
    """A hit whose quiet starts within this many beats of its onset is
    "short": the lull is where the bass goes quiet."""

    lull_ring_beats: float = LULL_RING_BEATS
    """A hit that rings on up to this many beats puts the lull on its OWN
    ONSET instead — the lever that moves the lull earlier where he moves
    it, and leaves it alone where he did not. It is BOUNDED ABOVE by
    `lull_blob_back_beats`: the onset is found by a look-back of that many
    beats, so a ring window at or past it makes the third branch (one beat
    before a long fade ends) unreachable and EVERY lull lands at the
    look-back cap — a blunt "always N beats back", not the rule. The sweep
    only offers values below it."""

    lull_blob_back_beats: float = LULL_BLOB_BACK_BEATS
    """How far back `blob_start` looks for the start of the last loud run.
    Widening it lets a genuinely longer hit reach its own onset."""

    lull_bias_beats: float = 0.0
    """A flat shift EARLIER, in beats, applied to the placed lull. The
    bluntest reading of "his lulls sit a beat and a half earlier" — and the
    one that also moves the 130-odd lulls he left alone, which is why it is
    a lever to be measured rather than an obvious fix."""

    # ── the charge (drop_detector.place_charge) ────────────────────────
    charge_back_min_beats: float = CHARGE_BACK_MIN_BEATS
    charge_back_max_beats: float = CHARGE_BACK_MAX_BEATS
    charge_default_beats: float = CHARGE_DEFAULT_BEATS
    """Where the charge is placed when no build stands out at all."""

    charge_score_floor: float = CHARGE_SCORE_FLOOR
    """How much build evidence a beat needs to be chosen as the charge."""

    no_charge_genres: tuple[str, ...] = ()
    """Genre words (matched case-insensitively, either way round, against
    the song's own genres) where the default is NO CHARGE."""

    no_charge_score_floor: Optional[float] = None
    """The bar a build must clear on a `no_charge_genres` song before a
    charge is placed; below it the sequence gets NO charge rather than the
    `charge_default_beats` fallback. None = no genre rule at all;
    float("inf") = never place a charge on those genres."""

    # ── the pre-drop (predrop_detector.spike / intro) ──────────────────
    predrop_lead_target_ms: Optional[int] = None
    """The lead his own pre-drops sit at; None keeps the shipped ranking
    (biggest jump for a spike, earliest onset for a vocal intro)."""

    predrop_lead_width_ms: int = 900
    """How fast the preference falls away from the target, in ms: a hit one
    width from the target counts for about half as much as one at it
    (`lead_preference`)."""

    def with_(self, **kw) -> "Tuning":
        """This tuning with some fields replaced (a sweep's one step)."""
        return replace(self, **kw)

    # ── the genre rule ────────────────────────────────────────────────
    def no_charge_song(self, genres: Optional[list[str]]) -> bool:
        """Whether this song falls under the genre "no charge" default:
        any of its genres matches any `no_charge_genres` word, either as a
        substring of the other (the same loose matching
        analysis_reader.training_profile_for_genres uses, so a profile
        genre "trap latino" matches the word "latino" and the other way
        round)."""
        if not self.no_charge_genres or not genres:
            return False
        lowered = [g.lower() for g in genres if g]
        for word in self.no_charge_genres:
            w = word.lower()
            if any(w in g or g in w for g in lowered):
                return True
        return False

    def charge_floor_for(self, genres: Optional[list[str]]) -> float:
        """The build-evidence bar for this song, and whether a build below
        it means NO charge: see `charge_fallback_for`."""
        if self.no_charge_score_floor is not None and self.no_charge_song(genres):
            return float(self.no_charge_score_floor)
        return float(self.charge_score_floor)

    def charge_fallback_for(self, genres: Optional[list[str]]) -> bool:
        """Whether a song with no build standing out still gets the
        `charge_default_beats` charge. False under the genre "no charge"
        default: there, no build means no charge."""
        return not (self.no_charge_score_floor is not None
                    and self.no_charge_song(genres))

    def differs_from(self, other: "Tuning") -> dict:
        """{field: (other's value, this one's)} for every field but the
        name — what a report prints as "what the retune changed"."""
        out = {}
        for f in self.__dataclass_fields__:
            if f == "name":
                continue
            a, b = getattr(other, f), getattr(self, f)
            if a != b:
                out[f] = (a, b)
        return out


def lead_preference(lead_ms: float, target_ms: Optional[float],
                    width_ms: float) -> float:
    """How much a pre-drop candidate's LEAD is worth, 1.0 at the target and
    falling away on both sides (1/(1+z^2), z = how many widths off). 1.0
    everywhere when there is no target, so the shipped ranking is untouched
    — the one function both pre-drop rules weigh their candidates with, so
    the spike and the vocal intro can never prefer different leads."""
    if target_ms is None:
        return 1.0
    z = (float(lead_ms) - float(target_ms)) / max(1.0, float(width_ms))
    return 1.0 / (1.0 + z * z)


BASELINE = Tuning(name="baseline")
"""The rules exactly as they shipped — every field its old constant."""


# The genres his charge-off edits cluster on. Drawn from the genre words on
# the songs he edited (profile `artist_genre` / capture-sidecar `genres`),
# not from an artist list: an artist list cannot generalise to a song he has
# never played, which is the whole point of a default.
LATIN_URBAN_GENRES = (
    "reggaeton", "trap latino", "urbano latino", "latin hip hop",
    "argentine trap", "dembow", "perreo", "latin trap",
)

TUNED = Tuning(
    name="retuned",
    # The ONE lever the measurement supports. Chosen on the TRAIN half of
    # his edited songs by
    #   .venv/bin/python scripts/check_drop_training.py --sweep
    # and reported on the HELD-OUT half; data/drop-training/report.md
    # carries both tables.
    #
    # At 0.10 the genre default suppresses only the genuinely weakest
    # builds: it gets 28.6% of his charge-OFF sequences right (the rules
    # got 0% — they always place a charge) while still placing one on 91.2%
    # of the sequences where he KEPT it, which is six fewer charge edits
    # left for him per 92 charge decisions on the train half. A HIGHER bar
    # looks better on balanced accuracy and is worse in plain count: at
    # 0.45 it catches 85.7% of the switch-offs but places no charge on more
    # than half the sequences he wanted one on. See drop_training.py's
    # `charge` note for why balanced accuracy is the wrong objective here.
    no_charge_genres=LATIN_URBAN_GENRES,
    no_charge_score_floor=0.10,
)
"""WHAT SHIPS, and ONLY what the held-out measurement supports.

THREE LEVERS WERE BUILT, MEASURED AND LEFT OFF — they are parameters above
with their shipped defaults, not dead code, and the next pass has the
per-edit log to re-measure them against more data:

  * THE LULL (`lull_ring_beats`, `lull_blob_back_beats`, `lull_bias_beats`).
    Every value tried was WORSE than the shipped rule on the train half.
    The reason is in the data, not the lever: of the lulls he MOVED the
    rule is within a beat on 29%, and no setting of these three lifts that
    without breaking the ~130 lulls he LEFT ALONE, where the rule is within
    a beat 100% of the time. A flat 1-beat-earlier bias — the bluntest
    reading of "his lulls sit a beat and a half earlier" — drops that 100%
    to 10%. His lull moves are real and this rule's shape cannot express
    them; that is a finding, not a tuning.

  * THE PRE-DROP LEAD (`predrop_lead_target_ms`). It works — a target of
    850 ms moves 12 of the 63 pre-drops the rules propose on his edited
    songs, always to a shorter lead — and it cannot be SHOWN to help:
    only 43 of his sequences carry a hand-placed pre-drop, the rules
    propose a sequence at all for 18 of those, and find a pre-drop on 7.
    Seven samples cannot support a number. The measurement also found
    where the real gap is: even after re-ranking, the long vocal-intro
    leads stay long (4.0 s -> 3.9 s, 3.4 s -> 3.1 s) because no passing
    entry sits near 850 ms. The problem is pre-drop RECALL — the two
    rules' own thresholds — not which candidate wins.

Changing any number here changes what an unchanged song would produce, so
drop_detector.DETECTOR_VERSION must be bumped with it."""

ACTIVE = TUNED
"""The tuning the shipped detector uses when a caller names none."""
