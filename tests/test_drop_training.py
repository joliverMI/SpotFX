"""TRAINING ON HIS EDITS (spectra/services/drop_training.py) — the labels,
the splits, the score, and the ONE rule the apply script can never break.

The Admiral, 2026-11-29, proposal 4: a train/test split has to prove the
retune on HELD-OUT edits. These hold the parts that decide whether such a
proof means anything: that a label reads his verdict and his final handles
correctly, that an untouched detection is NEVER a label ("untouched ones
are neutral", 2026-11-10), that `has_his_edits` is wider than "has a
label", that the splits are grouped by song and deterministic, and that
every measure counts what its name says.

Synthetic store dicts throughout — never his storage.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

import pytest


def _entry(*, beat=500.0, sequences=None, overrides=None, added=None) -> dict:
    out: dict = {"detected": {"beat_ms": beat, "sequences": sequences or []}}
    if overrides is not None:
        out["overrides"] = overrides
    if added is not None:
        out["added"] = added
    return out


def _snap(drop, lull=None, charge=None, score=0.8, tier="suggested") -> dict:
    return {"drop_ms": drop, "lull_ms": lull, "charge_ms": charge,
            "score": score, "tier": tier}


# ── the labels ─────────────────────────────────────────────────────────────

def test_a_confirm_with_nothing_moved_is_a_positive_for_all_three_handles():
    from spectra.services import drop_training as dt
    labs = dt.labels_for_song("u", _entry(overrides={
        "drop:40000": {"detected": _snap(40000, 36000, 31000), "state": "confirmed"}}))
    assert len(labs) == 1
    lab = labs[0]
    assert lab.positive and not lab.negative and lab.verdict == "confirmed"
    # his values ARE the snapshot's where he moved nothing
    assert (lab.drop_ms, lab.lull_ms, lab.charge_ms) == (40000, 36000, 31000)
    assert lab.moved == () and lab.at == 40000


def test_a_dismissal_is_a_negative_and_an_unstated_edit_is_neither():
    from spectra.services import drop_training as dt
    labs = {lab.key: lab for lab in dt.labels_for_song("u", _entry(overrides={
        "drop:1000": {"detected": _snap(1000), "state": "dismissed"},
        "drop:2000": {"detected": _snap(2000), "lull_ms": 1800}}))}
    assert labs["drop:1000"].negative and not labs["drop:1000"].positive
    assert not labs["drop:2000"].positive and not labs["drop:2000"].negative


def test_his_moved_handles_win_over_the_snapshot_and_are_named():
    from spectra.services import drop_training as dt
    lab = dt.labels_for_song("u", _entry(overrides={
        "drop:40000": {"detected": _snap(40000, 36000, 31000), "state": "confirmed",
                       "lull_ms": 35000}}))[0]
    assert lab.lull_ms == 35000 and lab.charge_ms == 31000
    assert lab.moved == ("lull",)
    # the label still sits where the DETECTOR put the drop, so a candidate
    # is matched against what it proposed
    assert lab.at == 40000


def test_charge_off_is_read_from_either_the_flag_or_the_part():
    from spectra.services import drop_training as dt
    labs = {lab.key: lab for lab in dt.labels_for_song("u", _entry(overrides={
        "drop:1000": {"detected": _snap(1000, 900, 500), "state": "confirmed",
                      "charge_off": True},
        "drop:2000": {"detected": _snap(2000, 1900, 1500), "state": "confirmed",
                      "parts": {"charge": "off", "drop": "on"}}}))}
    assert labs["drop:1000"].charge_off and labs["drop:2000"].charge_off


def test_an_added_sequence_is_a_positive_the_detector_missed():
    from spectra.services import drop_training as dt
    lab = dt.labels_for_song("u", _entry(added=[
        {"id": "added:ab", "drop_ms": 70000, "lull_ms": 66000, "charge_ms": 61000}]))[0]
    assert lab.kind == "added" and lab.positive and lab.at == 70000


def test_a_mine_override_is_not_a_label_but_IS_an_edit():
    """A `mine:` row is about one of HIS OWN drops' pre-drop, not about a
    detection — no training label, and still a song he has touched."""
    from spectra.services import drop_training as dt
    entry = _entry(overrides={"mine:trig1": {"pre_drop_ms": 1000}})
    assert dt.labels_for_song("u", entry) == []
    assert dt.has_his_edits(entry) is True


def test_an_untouched_song_carries_no_labels_and_no_edits():
    from spectra.services import drop_training as dt
    entry = _entry(sequences=[{"key": "drop:1000", "drop_ms": 1000}])
    assert dt.labels_for_song("u", entry) == []
    assert dt.has_his_edits(entry) is False
    assert dt.labelled_songs({"u": entry}) == {}


@pytest.mark.parametrize("entry,expected", [
    ({}, False),
    ({"detected": {"sequences": [{"key": "drop:1"}]}}, False),
    ({"overrides": {}}, False),
    ({"added": []}, False),
    ({"overrides": {"drop:1": {"state": "confirmed"}}}, True),
    ({"overrides": {"drop:1": {"lull_ms": 5}}}, True),
    ({"overrides": {"mine:x": {"pre_drop_off": True}}}, True),
    ({"added": [{"id": "added:1", "drop_ms": 1}]}, True),
])
def test_has_his_edits_is_the_wide_predicate_the_apply_script_uses(entry, expected):
    from spectra.services import drop_training as dt
    assert dt.has_his_edits(entry) is expected


# ── the splits ─────────────────────────────────────────────────────────────

def test_the_split_is_deterministic_and_disjoint():
    from spectra.services import drop_training as dt
    uris = [f"spotify:track:{i:04d}" for i in range(200)]
    a = dt.split_songs(uris)
    b = dt.split_songs(list(reversed(uris)))
    assert a == b                                     # no RNG, no order effect
    train, test = a
    assert not (set(train) & set(test))
    assert sorted(train + test) == sorted(uris)
    assert 0.25 < len(test) / len(uris) < 0.55


def test_grouped_folds_hold_every_song_out_exactly_once():
    from spectra.services import drop_training as dt
    uris = [f"spotify:track:{i:04d}" for i in range(97)]
    folds = dt.grouped_folds(uris, folds=5)
    held = [u for _tr, h in folds for u in h]
    assert sorted(held) == sorted(uris)              # every label, once
    assert len(held) == len(set(held))
    for train, h in folds:
        assert not (set(train) & set(h))             # a fold never sees its own
        assert sorted(train + h) == sorted(uris)
    assert folds == dt.grouped_folds(list(reversed(uris)), folds=5)


def test_the_temporal_split_holds_out_the_newest_edits():
    from spectra.services import drop_training as dt
    songs = {}
    for i, uri in enumerate(("a", "b", "c", "d", "e")):
        songs[uri] = dt.labels_for_song(uri, _entry(overrides={
            "drop:1000": {"detected": _snap(1000), "state": "confirmed",
                          "at": 1000 + i}}))
    train, test = dt.temporal_split(songs, test_share=0.4)
    assert test == ["d", "e"] and train == ["a", "b", "c"]


# ── the score ──────────────────────────────────────────────────────────────

@dataclass
class _Seq:
    drop_ms: int
    lull_ms: Optional[int] = None
    charge_ms: Optional[int] = None
    pre_drop: Optional[dict] = None


@dataclass
class _Det:
    beat_ms: float = 500.0
    sequences: list = field(default_factory=list)


def test_detection_counts_found_missed_false_and_rejected():
    from spectra.services import drop_training as dt
    labs = dt.labels_for_song("u", _entry(overrides={
        "drop:10000": {"detected": _snap(10000), "state": "confirmed"},
        "drop:20000": {"detected": _snap(20000), "state": "confirmed"},
        "drop:30000": {"detected": _snap(30000), "state": "dismissed"},
        "drop:40000": {"detected": _snap(40000), "state": "dismissed"}}))
    det = _Det(sequences=[_Seq(10_200), _Seq(30_100)])   # both within a beat
    s = dt.score_song(labs, det)
    assert (s.found, s.missed, s.false, s.rejected) == (1, 1, 1, 1)
    tot = dt.totals([s])
    assert tot["precision"] == 0.5 and tot["recall"] == 0.5 and tot["f1"] == 0.5


def test_a_candidate_more_than_a_beat_away_is_not_the_labelled_drop():
    from spectra.services import drop_training as dt
    labs = dt.labels_for_song("u", _entry(overrides={
        "drop:10000": {"detected": _snap(10000), "state": "confirmed"}}))
    assert dt.score_song(labs, _Det(sequences=[_Seq(10_600)])).missed == 1
    assert dt.score_song(labs, _Det(sequences=[_Seq(10_400)])).found == 1


def test_placement_is_only_scored_where_he_said_it_is_a_drop():
    from spectra.services import drop_training as dt
    labs = dt.labels_for_song("u", _entry(overrides={
        "drop:10000": {"detected": _snap(10000, 9000, 5000), "state": "dismissed"}}))
    s = dt.score_song(labs, _Det(sequences=[_Seq(10_000, 8000, 4000)]))
    assert s.lull_err_beats == [] and s.charge_on_right == 0


def test_an_unmoved_lull_and_a_moved_one_are_counted_apart():
    from spectra.services import drop_training as dt
    labs = dt.labels_for_song("u", _entry(overrides={
        "drop:10000": {"detected": _snap(10000, 9000), "state": "confirmed"},
        "drop:20000": {"detected": _snap(20000, 19000), "state": "confirmed",
                       "lull_ms": 18_000}}))
    s = dt.score_song(labs, _Det(sequences=[_Seq(10_000, 9000), _Seq(20_000, 19_000)]))
    assert s.lull_err_unmoved == [0.0]                # exactly where he left it
    assert s.lull_err_moved == [2.0]                  # a beat is 500 ms
    tot = dt.totals([s])
    assert tot["lull_unmoved_within_1_beat"] == 1.0
    assert tot["lull_moved_within_1_beat"] == 0.0


def test_charge_presence_counts_both_classes_and_the_edits_left():
    from spectra.services import drop_training as dt
    labs = dt.labels_for_song("u", _entry(overrides={
        # he wants none, and a candidate places one — wrong
        "drop:10000": {"detected": _snap(10000, 9000, 5000), "state": "confirmed",
                       "charge_off": True},
        # he wants none, and a candidate places none — right
        "drop:20000": {"detected": _snap(20000, 19000, 15000), "state": "confirmed",
                       "charge_off": True},
        # he wants one, and a candidate places one — right
        "drop:30000": {"detected": _snap(30000, 29000, 25000), "state": "confirmed"},
        # he wants one, and a candidate places none — wrong
        "drop:40000": {"detected": _snap(40000, 39000, 35000), "state": "confirmed"}}))
    det = _Det(sequences=[_Seq(10_000, 9000, 5000), _Seq(20_000, 19_000, None),
                          _Seq(30_000, 29_000, 25_000), _Seq(40_000, 39_000, None)])
    tot = dt.totals([dt.score_song(labs, det)])
    assert (tot["charge_off_right"], tot["charge_on_right"]) == (1, 1)
    assert tot["charge_off_rate"] == 0.5 and tot["charge_on_rate"] == 0.5
    assert tot["charge_accuracy"] == 0.5 and tot["charge_balanced"] == 0.5
    assert tot["charge_edits_left"] == 2 and tot["charge_decisions"] == 4


def test_the_headline_uses_plain_charge_accuracy_not_balanced():
    """The one way this measure could have misled the whole retune, in
    miniature. He keeps the charge twice as often as he switches it off, so
    balanced accuracy — which weights each switch-off twice as heavily —
    ranks a HIGH genre bar first, while the plain count says that bar leaves
    him MORE charge edits than the rules do. The headline follows the count
    (drop_training.py's own `charge` note); this is the real shape of what
    the sweep found at floor 0.45."""
    from spectra.services import drop_training as dt
    overrides = {}
    for i in range(4):          # four he KEPT
        at = 10_000 + i * 10_000
        overrides[f"drop:{at}"] = {"detected": _snap(at, at - 1000, at - 5000),
                                   "state": "confirmed"}
    for i in range(2):          # two he switched OFF
        at = 90_000 + i * 10_000
        overrides[f"drop:{at}"] = {"detected": _snap(at, at - 1000, at - 5000),
                                   "state": "confirmed", "charge_off": True}
    labs = dt.labels_for_song("u", _entry(overrides=overrides))
    drops = [10_000, 20_000, 30_000, 40_000, 90_000, 100_000]
    # the rules: a charge on every sequence
    rules = _Det(sequences=[_Seq(d, d - 1000, d - 5000) for d in drops])
    # a HIGH genre bar: both switch-offs right, and only one of the four
    # he kept still gets its charge
    high = _Det(sequences=[_Seq(d, d - 1000, d - 5000 if d == 10_000 else None)
                           for d in drops])
    r = dt.totals([dt.score_song(labs, rules)])
    h = dt.totals([dt.score_song(labs, high)])
    assert (r["charge_off_rate"], r["charge_on_rate"]) == (0.0, 1.0)
    assert (h["charge_off_rate"], h["charge_on_rate"]) == (1.0, 0.25)
    assert h["charge_balanced"] > r["charge_balanced"]      # balanced prefers the bar
    assert h["charge_accuracy"] < r["charge_accuracy"]      # the count does not
    assert h["charge_edits_left"] == 3 and r["charge_edits_left"] == 2
    assert dt.headline(h) < dt.headline(r)                  # the headline follows the count


def test_the_pre_drop_is_scored_only_where_he_placed_one():
    from spectra.services import drop_training as dt
    labs = dt.labels_for_song("u", _entry(overrides={
        # he placed one at a 900 ms lead
        "drop:10000": {"detected": _snap(10000, 9000), "state": "confirmed",
                       "pre_drop_ms": 9100, "pre_drop_kind": "spike"},
        # he placed none: whatever the rules find here is unlabelled
        "drop:20000": {"detected": _snap(20000, 19000), "state": "confirmed"}}))
    det = _Det(sequences=[
        _Seq(10_000, 9000, pre_drop={"ms": 9300, "kind": "spike"}),
        _Seq(20_000, 19_000, pre_drop={"ms": 17_000, "kind": "intro"})])
    tot = dt.totals([dt.score_song(labs, det)])
    assert tot["pre_drop_labels"] == 1 and tot["pre_drop_found"] == 1
    assert tot["pre_drop_kind_right"] == 1
    assert tot["pre_drop_median_err_ms"] == 200
    assert tot["pre_drop_within_500ms"] == 1.0


def test_a_rate_nothing_measured_is_none_not_zero():
    from spectra.services import drop_training as dt
    tot = dt.totals([])
    assert tot["precision"] is None and tot["recall"] is None
    assert tot["charge_accuracy"] is None and tot["lull_within_1_beat"] is None
    assert dt.headline(tot) is None
