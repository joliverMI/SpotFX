"""TRAINING THE DROP DETECTOR ON HIS OWN EDITS — the labels, the split and
the score.

THE SET. His drop store is the only clean labelled set the detector has
ever had (the drop-edits inventory,
/home/javi/fleet-spotfx/data/drop-edits-inventory/report.md). Every
override keeps the detector's own proposal as a `detected` snapshot taken
at his FIRST edit, beside his final values, so each one reads as a
before/after:

  CONFIRMED    this is a drop, and (unless he moved a handle) the places
               the detector chose are right — a confirm with nothing moved
               is a success label for all three handles, not a blank.
  DISMISSED    "not a drop": the detector should not propose one here.
  ADDED        he placed a whole sequence the detector had nothing within
               two beats of: a drop it MISSED.
  charge off   he wants no charge on this sequence.
  lull/charge/pre-drop moved   his place, against the detector's.

THE ADMIRAL'S OWN TERMS (2026-11-10, and again 2026-11-29): "his edited
sequences count as approved in full, untouched ones are neutral". So an
untouched detection is never a label here — not a positive and not a
negative — and a side-by-side scored comparison on the songs he edited is
what has to come first.

THE SPLIT (proposal 4). Grouped BY SONG, never by sequence: FINA alone
carries 16 overrides and VUELVE CANDY B 11, so a sequence-level split would
fit one song's taste on the train half and score it again on the test half.
Everything here is deterministic (a stable hash of the URI, no RNG state),
so the same songs are held out on every run and across processes — a sweep
cannot wander into held-out data by re-rolling.

THREE VIEWS, and `grouped_folds` is the one that decides:

  `grouped_folds`   the partition behind the PRIMARY measure: every song
                    held out exactly once. What makes it a real out-of-
                    sample measure is what the caller does with it — the
                    harness CHOOSES the tuning afresh on each fold's train
                    songs and scores that choice on its held-out songs
                    (scripts/check_drop_training.py's `refit_kfold`), so
                    every label is scored by a choice that never saw it.
                    Scoring one FIXED tuning over all the folds' held-out
                    songs would not be out of sample at all: it is just
                    "all songs", including the ones that chose the number.
                    This exists because the single split below could not
                    answer the question — with 80 edited songs and a
                    minority signal carried by 45 labels, one 60/40 cut
                    left only 5 of those 45 in the test half, where a
                    two-sequence difference swamps the measurement.
  `split_songs`     ONE 60/40 cut, kept as the sweep's own train/test wall
                    (a sweep must choose its numbers on a fixed half, never
                    on a rotation) and reported as a second view.
  `temporal_split`  the songs whose last edit is NEWEST held out — the view
                    the inventory asked for (section 5), nearest to the
                    forward measure that comes after, and approximate
                    because `at` is a last-write time a bulk script has
                    rewritten before (section 2).

THE SCORE. `score_song` compares ONE candidate detection against one song's
labels and returns counts; `totals` sums them over songs and derives the
five measures that matter, each reported separately so a composite can
never hide a regression:

  detection   found/missed/false over confirmed + added (positive) and
              dismissed (negative), at one beat — precision, recall, F1
  lull        |candidate - his| in beats on every confirmed sequence whose
              lull is on, split into the ones he MOVED and the ones he left
              alone (both are labels: an unmoved lull is "this was right")
  charge      his charge-off vs charge-kept as a classification. Reported
              THREE ways, because the choice of measure decides the genre
              "no charge" default's whole verdict: `charge_accuracy` (how
              many of his charge decisions the detector gets right —
              equivalently, how FEW charge edits he is left with),
              `charge_balanced` (the mean of the two per-class rates) and
              the two rates themselves. BALANCED IS NOT THE OBJECTIVE: he
              keeps the charge about three times as often as he switches it
              off, so balanced accuracy weights each switch-off three times
              as heavily as each keep and ranks a blanket "never place a
              charge on these genres" above the rules — while the plain
              count says that blanket default would leave him MORE charge
              edits, not fewer. `headline` uses the plain accuracy for
              exactly that reason; balanced stays in the table so the
              minority class is never invisible.
  charge place  |candidate - his| in beats where he kept the charge
  pre-drop    on the ones he placed by hand: found at all, same kind, and
              the lead error in ms

`headline` folds the four into one number for a sweep to maximise, equally
weighted. It is a tie-break between tunings, not a verdict: the component
table is the verdict.

NOTHING HERE WRITES, reads a live path, or touches his store: it is given
the store's own dict and a detection, and returns numbers. The isolation,
the CLI and the sweep are scripts/check_drop_training.py.
"""
from __future__ import annotations

import hashlib
import statistics
from dataclasses import dataclass, field
from typing import Any, Iterable, Optional

from spectra.services import drop_detector

ONE_BEAT = 1.0
"""How near a candidate drop must sit to a labelled one to BE it — the
drop-detection plan's own "found within one beat" (report section 5)."""

LULL_NEAR_BEATS = 1.0
CHARGE_NEAR_BEATS = 2.0
"""The plan's section 6 bars: a lull is placed within a beat, a charge
within two."""

PRE_DROP_NEAR_MS = 500
"""How near a candidate pre-drop's lead must sit to his own to count."""


# ── the labels ─────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Label:
    """One thing he said about one sequence of one song."""
    uri: str
    key: str
    kind: str                       # "override" | "added"
    verdict: str                    # "confirmed" | "dismissed" | "unstated"
    beat_ms: float
    # the detector's proposal when he first touched it (empty for `added`)
    det_drop_ms: Optional[int] = None
    det_lull_ms: Optional[int] = None
    det_charge_ms: Optional[int] = None
    det_score: Optional[float] = None
    det_tier: Optional[str] = None
    # his final values
    drop_ms: Optional[int] = None
    lull_ms: Optional[int] = None
    charge_ms: Optional[int] = None
    charge_off: bool = False
    lull_off: bool = False
    pre_drop_ms: Optional[int] = None
    pre_drop_kind: Optional[str] = None
    pre_drop_off: bool = False
    pre_drop_moved: bool = False
    moved: tuple[str, ...] = ()     # which handles he actually moved
    at_ms: Optional[int] = None

    @property
    def positive(self) -> bool:
        """Should the detector propose a drop here? Confirmed and added
        yes; dismissed no; an override with no state (a handle-only edit
        from before "any edit approves") is neither."""
        return self.verdict == "confirmed" or self.kind == "added"

    @property
    def negative(self) -> bool:
        return self.verdict == "dismissed"

    @property
    def at(self) -> Optional[int]:
        """Where the label sits in the song: the detector's own drop for an
        override (so a candidate is matched against what it proposed), his
        drop for one he added."""
        return self.det_drop_ms if self.det_drop_ms is not None else self.drop_ms


def _int(v: Any) -> Optional[int]:
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _float(v: Any) -> Optional[float]:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _part_off(ov: dict, part: str) -> bool:
    parts = ov.get("parts")
    return isinstance(parts, dict) and parts.get(part) == "off"


def labels_for_song(uri: str, entry: dict) -> list[Label]:
    """Every label one song's stored entry carries. `entry` is the store's
    own per-song dict (`drop_sequences.stored(uri)`), read-only."""
    det = entry.get("detected") or {}
    beat = _float(det.get("beat_ms")) or 500.0
    out: list[Label] = []
    for key, ov in (entry.get("overrides") or {}).items():
        if not isinstance(ov, dict) or not str(key).startswith("drop:"):
            continue          # a "mine:" override is about HIS OWN drop's
            # pre-drop, not about a detection the detector proposed
        snap = ov.get("detected") or {}
        state = ov.get("state")
        verdict = state if state in ("confirmed", "dismissed") else "unstated"
        moved = tuple(h for h in ("drop", "lull", "charge")
                      if ov.get(f"{h}_ms") is not None)
        det_lull, det_charge = _int(snap.get("lull_ms")), _int(snap.get("charge_ms"))
        out.append(Label(
            uri=uri, key=str(key), kind="override", verdict=verdict, beat_ms=beat,
            det_drop_ms=_int(snap.get("drop_ms")) or drop_detector.key_ms(str(key)),
            det_lull_ms=det_lull, det_charge_ms=det_charge,
            det_score=_float(snap.get("score")), det_tier=snap.get("tier"),
            drop_ms=_int(ov.get("drop_ms")) if ov.get("drop_ms") is not None
            else _int(snap.get("drop_ms")),
            lull_ms=_int(ov.get("lull_ms")) if ov.get("lull_ms") is not None else det_lull,
            charge_ms=_int(ov.get("charge_ms")) if ov.get("charge_ms") is not None
            else det_charge,
            charge_off=bool(ov.get("charge_off")) or _part_off(ov, "charge"),
            lull_off=bool(ov.get("lull_off")) or _part_off(ov, "lull"),
            pre_drop_ms=_int(ov.get("pre_drop_ms")),
            pre_drop_kind=ov.get("pre_drop_kind"),
            pre_drop_off=bool(ov.get("pre_drop_off")) or _part_off(ov, "pre_drop"),
            pre_drop_moved=ov.get("pre_drop_ms") is not None,
            moved=moved, at_ms=_int(ov.get("at"))))
    for rec in entry.get("added") or []:
        if not isinstance(rec, dict):
            continue
        out.append(Label(
            uri=uri, key=str(rec.get("id") or "added"), kind="added",
            verdict="confirmed", beat_ms=beat,
            drop_ms=_int(rec.get("drop_ms")), lull_ms=_int(rec.get("lull_ms")),
            charge_ms=_int(rec.get("charge_ms")),
            charge_off=bool(rec.get("charge_off")) or _part_off(rec, "charge"),
            lull_off=rec.get("lull_ms") is None,
            pre_drop_ms=_int(rec.get("pre_drop_ms")),
            pre_drop_kind=rec.get("pre_drop_kind"),
            pre_drop_off=bool(rec.get("pre_drop_off")),
            pre_drop_moved=rec.get("pre_drop_ms") is not None,
            at_ms=_int(rec.get("at"))))
    return [lab for lab in out if lab.at is not None]


def labelled_songs(store: dict) -> dict[str, list[Label]]:
    """{uri: labels} for every song he has edited, songs with none left
    out. `store` is the whole drop-sequence file (`all_stored()`)."""
    out = {}
    for uri, entry in (store or {}).items():
        if not isinstance(entry, dict):
            continue
        labs = labels_for_song(uri, entry)
        if labs:
            out[uri] = labs
    return out


def has_his_edits(entry: Any) -> bool:
    """Whether this song carries ANY edit of his — the predicate the apply
    script must never cross. True for an override of any kind (including a
    `mine:` pre-drop and a state-less handle edit) and for any added
    sequence; False only for a song whose entry is a bare detection.

    Deliberately WIDER than `labelled_songs`: a song whose only override is
    a `mine:` row carries no training label but is still a song he has
    touched, and the Admiral's instruction is to apply the retune ONLY to
    songs he has NOT edited."""
    if not isinstance(entry, dict):
        return False
    ovs = entry.get("overrides")
    if isinstance(ovs, dict) and any(isinstance(v, dict) for v in ovs.values()):
        return True
    added = entry.get("added")
    return bool(isinstance(added, list) and added)


# ── the split ──────────────────────────────────────────────────────────────

def _bucket(uri: str, buckets: int) -> int:
    """A stable bucket for a song: sha1 of the URI, so the same songs are
    held out on every run and in every process (no RNG state, nothing to
    seed wrong)."""
    h = hashlib.sha1(uri.encode("utf-8")).hexdigest()
    return int(h[:8], 16) % max(1, buckets)


def split_songs(uris: Iterable[str], *, test_share: float = 0.4,
                buckets: int = 10) -> tuple[list[str], list[str]]:
    """(train, test) song lists, grouped by song and deterministic. The
    last `test_share` of the buckets are the test half."""
    cut = max(1, min(buckets - 1, round(buckets * (1.0 - test_share))))
    train, test = [], []
    for uri in sorted(uris):
        (train if _bucket(uri, buckets) < cut else test).append(uri)
    return train, test


def grouped_folds(uris: Iterable[str], *, folds: int = 5
                  ) -> list[tuple[list[str], list[str]]]:
    """[(train, held-out)] × `folds`, grouped by song, every song held out
    exactly once. Deterministic: the fold a song lands in is its stable
    bucket, so the same partition comes back on every run.

    THE PRIMARY MEASURE (see the module docstring): a tuning is fitted on
    each fold's train songs and scored on its held-out songs, and the fold
    scores are summed, so every label is counted exactly once and out of
    sample."""
    n = max(2, int(folds))
    by_fold: list[list[str]] = [[] for _ in range(n)]
    for uri in sorted(uris):
        by_fold[_bucket(uri, n)].append(uri)
    out = []
    for k in range(n):
        held = by_fold[k]
        train = [u for j in range(n) if j != k for u in by_fold[j]]
        if held and train:
            out.append((train, held))
    return out


def temporal_split(songs: dict[str, list[Label]], *, test_share: float = 0.4
                   ) -> tuple[list[str], list[str]]:
    """(train, test) with the most RECENTLY edited songs held out — the
    inventory's second view (section 5): nearer to the forward measure,
    and approximate because `at` is a last-write time that a bulk script
    has rewritten before (section 2)."""
    stamped = sorted(songs, key=lambda u: (max((lab.at_ms or 0) for lab in songs[u]), u))
    n_test = max(1, int(round(len(stamped) * test_share))) if stamped else 0
    return stamped[:len(stamped) - n_test], stamped[len(stamped) - n_test:]


# ── scoring one song ───────────────────────────────────────────────────────

@dataclass
class SongScore:
    """Raw counts for one song — summed by `totals`, never read alone."""
    found: int = 0                 # positives a candidate proposed
    missed: int = 0                # positives it did not
    false: int = 0                 # negatives it proposed anyway
    rejected: int = 0              # negatives it correctly did not
    lull_err_beats: list[float] = field(default_factory=list)
    lull_err_moved: list[float] = field(default_factory=list)
    lull_err_unmoved: list[float] = field(default_factory=list)
    lull_missing: int = 0          # he has a lull, the candidate placed none
    charge_off_right: int = 0      # he wants none, the candidate placed none
    charge_off_wrong: int = 0      # he wants none, it placed one
    charge_on_right: int = 0       # he wants one, it placed one
    charge_on_wrong: int = 0       # he wants one, it placed none
    charge_err_beats: list[float] = field(default_factory=list)
    pre_found: int = 0
    pre_none: int = 0
    pre_kind_right: int = 0
    pre_lead_err_ms: list[float] = field(default_factory=list)

    def add(self, other: "SongScore") -> None:
        for f, v in self.__dict__.items():
            o = getattr(other, f)
            if isinstance(v, list):
                v.extend(o)
            else:
                setattr(self, f, v + o)


def _near(cands: list[Any], ms: Optional[int], tol: float) -> Optional[Any]:
    """The candidate sequence nearest `ms` within `tol`, or None."""
    if ms is None or not cands:
        return None
    best, best_d = None, None
    for c in cands:
        d = abs(int(c.drop_ms) - int(ms))
        if d <= tol and (best_d is None or d < best_d):
            best, best_d = c, d
    return best


def score_song(labels: list[Label], detection: Any) -> SongScore:
    """One song's labels against one candidate detection
    (drop_detector.SongDetection). `detection.sequences` is what the
    candidate proposes; a label's `at` is where it sits."""
    out = SongScore()
    seqs = list(getattr(detection, "sequences", None) or [])
    beat = float(getattr(detection, "beat_ms", 0.0) or 0.0)
    for lab in labels:
        b = beat or lab.beat_ms or 500.0
        hit = _near(seqs, lab.at, ONE_BEAT * b)
        if lab.positive:
            if hit is None:
                out.missed += 1
            else:
                out.found += 1
        elif lab.negative:
            if hit is None:
                out.rejected += 1
            else:
                out.false += 1
        if hit is None or not lab.positive:
            continue
        # ── placement, only where he said this IS a drop ──────────────
        if lab.lull_ms is not None and not lab.lull_off:
            if hit.lull_ms is None:
                out.lull_missing += 1
            else:
                err = abs(int(hit.lull_ms) - int(lab.lull_ms)) / b
                out.lull_err_beats.append(err)
                (out.lull_err_moved if "lull" in lab.moved
                 else out.lull_err_unmoved).append(err)
        if lab.charge_off:
            if hit.charge_ms is None:
                out.charge_off_right += 1
            else:
                out.charge_off_wrong += 1
        elif lab.charge_ms is not None:
            if hit.charge_ms is None:
                out.charge_on_wrong += 1
            else:
                out.charge_on_right += 1
                out.charge_err_beats.append(
                    abs(int(hit.charge_ms) - int(lab.charge_ms)) / b)
        # ── the pre-drop, only where he placed one by hand ────────────
        if lab.pre_drop_moved and lab.pre_drop_ms is not None and not lab.pre_drop_off:
            pre = hit.pre_drop if isinstance(hit.pre_drop, dict) else None
            if not pre or pre.get("ms") is None:
                out.pre_none += 1
            else:
                out.pre_found += 1
                if lab.pre_drop_kind and pre.get("kind") == lab.pre_drop_kind:
                    out.pre_kind_right += 1
                out.pre_lead_err_ms.append(abs(int(pre["ms"]) - int(lab.pre_drop_ms)))
    return out


# ── summing and the measures ───────────────────────────────────────────────

def _share(xs: list[float], bar: float) -> Optional[float]:
    return (sum(1 for x in xs if x <= bar) / len(xs)) if xs else None


def _median(xs: list[float]) -> Optional[float]:
    return round(statistics.median(xs), 3) if xs else None


def totals(scores: Iterable[SongScore]) -> dict:
    """The five measures, from the summed counts. Every rate is None when
    nothing was measured — never 0.0, which would read as a failure."""
    t = SongScore()
    for s in scores:
        t.add(s)
    pos = t.found + t.missed
    prop_pos = t.found + t.false
    recall = (t.found / pos) if pos else None
    precision = (t.found / prop_pos) if prop_pos else None
    f1 = (2 * precision * recall / (precision + recall)
          if precision and recall and (precision + recall) else None)
    off_total = t.charge_off_right + t.charge_off_wrong
    on_total = t.charge_on_right + t.charge_on_wrong
    off_rate = (t.charge_off_right / off_total) if off_total else None
    on_rate = (t.charge_on_right / on_total) if on_total else None
    balanced = (statistics.mean([r for r in (off_rate, on_rate) if r is not None])
                if (off_rate is not None or on_rate is not None) else None)
    charge_total = off_total + on_total
    charge_right = t.charge_off_right + t.charge_on_right
    accuracy = (charge_right / charge_total) if charge_total else None
    lull_all = t.lull_err_beats
    pre_total = t.pre_found + t.pre_none
    return {
        "labels_positive": pos, "labels_negative": t.rejected + t.false,
        "found": t.found, "missed": t.missed,
        "false": t.false, "rejected": t.rejected,
        "precision": precision, "recall": recall, "f1": f1,
        "lull_compared": len(lull_all), "lull_missing": t.lull_missing,
        "lull_median_beats": _median(lull_all),
        "lull_within_1_beat": _share(lull_all, LULL_NEAR_BEATS),
        "lull_within_half_beat": _share(lull_all, 0.5),
        "lull_moved_compared": len(t.lull_err_moved),
        "lull_moved_median_beats": _median(t.lull_err_moved),
        "lull_moved_within_1_beat": _share(t.lull_err_moved, LULL_NEAR_BEATS),
        "lull_unmoved_compared": len(t.lull_err_unmoved),
        "lull_unmoved_median_beats": _median(t.lull_err_unmoved),
        "lull_unmoved_within_1_beat": _share(t.lull_err_unmoved, LULL_NEAR_BEATS),
        "charge_off_labels": off_total, "charge_on_labels": on_total,
        "charge_off_right": t.charge_off_right, "charge_on_right": t.charge_on_right,
        "charge_off_rate": off_rate, "charge_on_rate": on_rate,
        "charge_balanced": balanced, "charge_accuracy": accuracy,
        "charge_edits_left": (charge_total - charge_right) if charge_total else None,
        "charge_decisions": charge_total,
        "charge_compared": len(t.charge_err_beats),
        "charge_median_beats": _median(t.charge_err_beats),
        "charge_within_2_beats": _share(t.charge_err_beats, CHARGE_NEAR_BEATS),
        "pre_drop_labels": pre_total, "pre_drop_found": t.pre_found,
        "pre_drop_found_rate": (t.pre_found / pre_total) if pre_total else None,
        "pre_drop_kind_right": t.pre_kind_right,
        "pre_drop_median_err_ms": _median(t.pre_lead_err_ms),
        "pre_drop_within_500ms": _share(t.pre_lead_err_ms, PRE_DROP_NEAR_MS),
    }


HEADLINE_PARTS = ("f1", "lull_within_1_beat", "charge_accuracy", "pre_drop_score")
"""The four equally-weighted components of `headline`."""


def headline(tot: dict) -> Optional[float]:
    """ONE number for a sweep to maximise: the mean of detection F1, the
    share of lulls placed within a beat of his, the PLAIN charge-presence
    accuracy, and a pre-drop score (found × within 500 ms of his lead).
    None when nothing was measured. A TIE-BREAK, not a verdict — the
    component table is what a human reads.

    Plain, not balanced, charge accuracy: see the `charge` paragraph of
    this module's docstring. Balanced accuracy ranks a blanket genre
    no-charge default first while leaving him MORE edits than the rules,
    which is the one way this number could have mislead the whole retune."""
    found = tot.get("pre_drop_found_rate")
    near = tot.get("pre_drop_within_500ms")
    pre = (found * near) if (found is not None and near is not None) else None
    parts = [v for v in (tot.get("f1"), tot.get("lull_within_1_beat"),
                         tot.get("charge_accuracy"), pre) if v is not None]
    return round(statistics.mean(parts), 4) if parts else None


def with_headline(tot: dict) -> dict:
    """`totals` plus the two derived numbers a report prints."""
    found, near = tot.get("pre_drop_found_rate"), tot.get("pre_drop_within_500ms")
    out = dict(tot)
    out["pre_drop_score"] = (round(found * near, 4)
                             if (found is not None and near is not None) else None)
    out["headline"] = headline(tot)
    return out
