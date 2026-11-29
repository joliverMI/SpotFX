#!/usr/bin/env python3
"""THE LEARNED RANKER — A SIDE EXPERIMENT, NEVER THE LIVE PATH.

The Admiral, 2026-11-29, proposal 2, verbatim in its approved form: "A
learned ranker only as a side experiment, never the live path." So this
script is a MEASUREMENT and nothing else:

  * it imports no live module that could reach it back — nothing in
    spectra/ imports this file, and it writes no model, no weights and no
    setting anywhere;
  * it is scored on the SAME held-out split as the rules
    (spectra/services/drop_training.py's `split_songs`), so its number is
    comparable with scripts/check_drop_training.py's detection F1;
  * it answers ONE question — "is this candidate a drop?" — because that is
    the only question the inventory found enough labels for (190-odd
    positives, 70-odd negatives). Placement regressors on 43 moved lulls
    and 15 moved charges are not viable and are not attempted.

THE MODEL is a plain logistic regression in numpy, deliberately: the plan's
own method D was gradient-boosted trees over 74 features, and this repo has
no scikit-learn in requirements.txt (it is a published app dependency list,
not a lab). A linear model on a dozen features over 260 labels is the
honest size of model for this data, and adding a dependency for a side
experiment would be the wrong trade. Nothing here is a reason to ship one.

THE FEATURES are what the detector already knows about a candidate at
detection time — its own score and shape, where it sits in the song, how
crowded the song is, and the song's genre bucket. Nothing from his edits
leaks in (that would be the label).

READ-ONLY against the live checkout's storage (default /home/javi/SpotFX):
every file is copied into a throwaway temp directory first
(scripts/_drop_offline.py).

Run from repo root:
  .venv/bin/python scripts/experiment_drop_ranker.py
  .venv/bin/python scripts/experiment_drop_ranker.py --json out.json
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _drop_offline as offline           # noqa: E402

GENRE_BUCKETS = {
    "latin": ("reggaeton", "trap latino", "urbano latino", "latin", "dembow",
              "argentine trap", "perreo"),
    "edm": ("edm", "dubstep", "riddim", "house", "bass", "trap", "electro",
            "future", "melodic bass", "trance", "deathstep", "drum and bass"),
    "rock": ("rock", "metal", "metalcore", "punk", "grunge"),
    "pop": ("pop", "dance", "indie", "hip hop", "rap", "r&b", "soul"),
}

FEATURES = [
    "score", "rise", "step", "break_beats", "loud_before", "path_roll",
    "tier_confident", "capped", "position", "beats_in_song",
    "candidates_in_song", "gap_before_beats", "gap_after_beats",
    "energy", "energy_known", "genre_latin", "genre_edm", "genre_rock", "genre_pop",
]


def _bucket_flags(genres: list[str]) -> dict[str, float]:
    out = {f"genre_{b}": 0.0 for b in GENRE_BUCKETS}
    for bucket, words in GENRE_BUCKETS.items():
        for w in words:
            if any(w in g for g in genres):
                out[f"genre_{bucket}"] = 1.0
                break
    return out


def features_for(detection, song_genres: list[str], energies: dict) -> list[dict]:
    """One feature row per proposed sequence of one song."""
    seqs = sorted(detection.sequences, key=lambda s: s.drop_ms)
    beat = float(detection.beat_ms or 500.0)
    duration = float(detection.duration_ms or 0.0) or 1.0
    flags = _bucket_flags(song_genres)
    rows = []
    for i, s in enumerate(seqs):
        before = (s.drop_ms - seqs[i - 1].drop_ms) / beat if i > 0 else 999.0
        after = (seqs[i + 1].drop_ms - s.drop_ms) / beat if i + 1 < len(seqs) else 999.0
        energy = energies.get(s.drop_ms)
        rows.append({
            "uri": detection.uri, "drop_ms": s.drop_ms,
            "score": float(s.score), "rise": float(s.rise), "step": float(s.step),
            "break_beats": min(float(s.break_beats), 32.0),
            "loud_before": 1.0 if s.loud_before else 0.0,
            "path_roll": 1.0 if s.path == "roll" else 0.0,
            "tier_confident": 1.0 if s.tier == "confident" else 0.0,
            "capped": 1.0 if s.capped else 0.0,
            "position": float(s.drop_ms) / duration,
            "beats_in_song": duration / beat / 100.0,
            "candidates_in_song": float(len(seqs)) / 10.0,
            "gap_before_beats": min(before, 64.0) / 10.0,
            "gap_after_beats": min(after, 64.0) / 10.0,
            "energy": float(energy) if energy is not None else 0.0,
            "energy_known": 0.0 if energy is None else 1.0,
            **flags,
        })
    return rows


# ── a logistic regression, in numpy ────────────────────────────────────────

def standardise(X: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    mu, sd = X.mean(axis=0), X.std(axis=0)
    sd = np.where(sd < 1e-9, 1.0, sd)
    return (X - mu) / sd, mu, sd


def fit_logistic(X: np.ndarray, y: np.ndarray, *, l2: float = 1.0,
                 steps: int = 4000, lr: float = 0.2) -> np.ndarray:
    """Weights (with an intercept column appended) by full-batch gradient
    descent on the L2-penalised log loss. Small, deterministic, no RNG."""
    n, d = X.shape
    Xi = np.hstack([X, np.ones((n, 1))])
    w = np.zeros(d + 1)
    # class weights, so a 73/27 split is not beaten by predicting "drop"
    pos = max(1.0, float(y.sum()))
    neg = max(1.0, float(len(y) - y.sum()))
    sw = np.where(y > 0.5, 0.5 * len(y) / pos, 0.5 * len(y) / neg)
    for _ in range(steps):
        p = 1.0 / (1.0 + np.exp(-np.clip(Xi @ w, -40, 40)))
        g = Xi.T @ (sw * (p - y)) / n
        g[:d] += l2 * w[:d] / n
        w -= lr * g
    return w


def predict(w: np.ndarray, X: np.ndarray) -> np.ndarray:
    Xi = np.hstack([X, np.ones((X.shape[0], 1))])
    return 1.0 / (1.0 + np.exp(-np.clip(Xi @ w, -40, 40)))


def auc(y: np.ndarray, p: np.ndarray) -> float | None:
    """Rank AUC by the Mann-Whitney form, ties counted at a half."""
    pos, neg = p[y > 0.5], p[y <= 0.5]
    if not len(pos) or not len(neg):
        return None
    greater = (pos[:, None] > neg[None, :]).sum()
    equal = (pos[:, None] == neg[None, :]).sum()
    return float((greater + 0.5 * equal) / (len(pos) * len(neg)))


def _num(v, places: int = 3) -> str:
    return "—" if v is None else f"{v:.{places}f}"


def at_threshold(y: np.ndarray, p: np.ndarray, thr: float) -> dict:
    keep = p >= thr
    tp = float(((y > 0.5) & keep).sum())
    fp = float(((y <= 0.5) & keep).sum())
    fn = float(((y > 0.5) & ~keep).sum())
    precision = tp / (tp + fp) if (tp + fp) else None
    recall = tp / (tp + fn) if (tp + fn) else None
    f1 = (2 * precision * recall / (precision + recall)
          if precision and recall and (precision + recall) else None)
    return {"threshold": round(thr, 3), "kept": int(keep.sum()),
            "precision": precision, "recall": recall, "f1": f1,
            "found": int(tp), "false": int(fp), "missed": int(fn)}


def threshold_for_recall(y: np.ndarray, p: np.ndarray, target: float) -> float:
    """The highest threshold that still keeps `target` recall — the only
    fair comparison with the rules, which are tuned for recall."""
    best = 0.0
    for thr in np.unique(np.round(p, 4)):
        r = at_threshold(y, p, float(thr))["recall"]
        if r is not None and r >= target:
            best = max(best, float(thr))
    return best


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--live-root", default="/home/javi/SpotFX")
    ap.add_argument("--test-share", type=float, default=0.4)
    ap.add_argument("--l2", type=float, default=1.0)
    ap.add_argument("--json")
    args = ap.parse_args()
    live_root = Path(args.live_root)
    store = offline.read_store(live_root)

    tmp = Path(tempfile.mkdtemp(prefix="drop_ranker_"))
    try:
        from spectra.services import drop_training
        songs = drop_training.labelled_songs(store)
        have = offline.isolate(live_root, tmp, list(songs))
        songs = {u: labs for u, labs in songs.items() if u in have}
        offline.hold_every_analysis(len(songs))
        from spectra.services import drop_detector, drop_tuning, song_genres
        thresholds = offline.room_thresholds()

        print("# The learned ranker — a side experiment, never the live path\n")
        print(f"- edited songs with audio: **{len(songs)}**")
        print(f"- thresholds (his room's): confident {thresholds[0]}, "
              f"suggested {thresholds[1]}, energy floor {thresholds[2]}")
        print("- the model: logistic regression in numpy, L2 "
              f"{args.l2}, class-balanced; features: {len(FEATURES)}\n")

        rows, ys, groups = [], [], []
        rule_found = rule_false = rule_missed = 0
        for uri, labs in songs.items():
            try:
                analysis = drop_detector.analyse(uri)
            except drop_detector.Unavailable:
                continue
            det = drop_detector.detect(analysis, confident_score=thresholds[0],
                                       suggested_score=thresholds[1],
                                       drop_floor=thresholds[2],
                                       tuning=drop_tuning.TUNED)
            energies = {s.drop_ms: drop_detector.final_energy_at(uri, s.drop_ms)
                        for s in det.sequences}
            beat = float(det.beat_ms or 500.0)
            # a proposed sequence's label: the nearest labelled one within a
            # beat. A proposal no label touches is UNLABELLED — "untouched
            # ones are neutral" (the Admiral, 2026-11-10) — and left out.
            for row in features_for(det, song_genres.genres_for(uri), energies):
                near, near_d = None, None
                for lab in labs:
                    if lab.at is None or not (lab.positive or lab.negative):
                        continue
                    d = abs(lab.at - row["drop_ms"])
                    if d <= beat and (near_d is None or d < near_d):
                        near, near_d = lab, d
                if near is None:
                    continue
                rows.append(row)
                ys.append(1.0 if near.positive else 0.0)
                groups.append(uri)
                if near.positive:
                    rule_found += 1
                else:
                    rule_false += 1
            # positives the rules never proposed are the rules' own misses;
            # the ranker cannot recover them (it only re-ranks proposals)
            for lab in labs:
                if not lab.positive or lab.at is None:
                    continue
                if not any(abs(s.drop_ms - lab.at) <= beat for s in det.sequences):
                    rule_missed += 1

        if not rows:
            print("FAILED: no labelled candidates")
            return 1
        X = np.array([[r[f] for f in FEATURES] for r in rows], dtype=float)
        y = np.array(ys, dtype=float)
        g = np.array(groups)
        Xs, _, _ = standardise(X)
        print(f"- labelled candidates the rules PROPOSED: **{len(rows)}** "
              f"({int(y.sum())} his drops, {int(len(y) - y.sum())} dismissed)")
        print(f"- the rules' own numbers on these: precision "
              f"{rule_found / max(1, rule_found + rule_false):.3f}, recall "
              f"{rule_found / max(1, rule_found + rule_missed):.3f} "
              f"({rule_missed} positives the rules never proposed — out of the "
              f"ranker's reach, since it only re-ranks what the rules found)\n")

        train_songs, test_songs = drop_training.split_songs(songs,
                                                            test_share=args.test_share)
        tr = np.isin(g, train_songs)
        te = ~tr
        out: dict = {"features": FEATURES, "labelled_candidates": len(rows),
                     "rules": {"found": rule_found, "false": rule_false,
                               "missed": rule_missed}}

        print("## Held-out split (the same songs as the rules' harness)\n")
        if te.sum() == 0 or tr.sum() == 0:
            print("FAILED: the split left one half empty")
            return 1
        w = fit_logistic(Xs[tr], y[tr], l2=args.l2)
        p_te, p_tr = predict(w, Xs[te]), predict(w, Xs[tr])
        a_te, a_tr = auc(y[te], p_te), auc(y[tr], p_tr)
        print(f"- train AUC **{_num(a_tr)}** on {int(tr.sum())} candidates "
              f"({len(train_songs)} songs)")
        print(f"- HELD-OUT AUC **{_num(a_te)}** on {int(te.sum())} candidates "
              f"({len(test_songs)} songs)\n")
        thr = threshold_for_recall(y[tr], p_tr, 1.0)
        rows_out = []
        print("| operating point | kept | precision | recall | F1 |")
        print("|---|---|---|---|---|")
        for name, t in (("keep everything (= the rules today)", 0.0),
                        ("train-fit, keep every positive", thr),
                        ("0.4", 0.4), ("0.5", 0.5), ("0.6", 0.6)):
            m = at_threshold(y[te], p_te, t)
            m["name"] = name
            rows_out.append(m)
            cells = " | ".join(_num(m[k]) for k in ("precision", "recall", "f1"))
            print(f"| {name} | {m['kept']} | {cells} |")
        print()
        out["held_out"] = {"auc_train": a_tr, "auc_test": a_te,
                           "operating_points": rows_out,
                           "train_songs": train_songs, "test_songs": test_songs}

        print("## Grouped 5-fold cross-validation (every song held out once)\n")
        # the SAME partition the rules' harness uses
        # (drop_training.grouped_folds), so the two numbers are comparable
        folds, aucs = [], []
        for k, (_train_songs, held) in enumerate(drop_training.grouped_folds(songs,
                                                                            folds=5)):
            m = np.isin(g, held)
            if m.sum() == 0 or (~m).sum() == 0 or y[m].sum() in (0, m.sum()):
                continue
            wk = fit_logistic(Xs[~m], y[~m], l2=args.l2)
            ak = auc(y[m], predict(wk, Xs[m]))
            if ak is not None:
                aucs.append(ak)
                folds.append({"fold": k, "songs": len(held),
                              "candidates": int(m.sum()), "auc": ak})
                print(f"- fold {k}: {len(held)} songs, {int(m.sum())} candidates, "
                      f"AUC **{_num(ak)}**")
        mean_auc = float(np.mean(aucs)) if aucs else None
        print(f"\nmean grouped-CV AUC: **{_num(mean_auc)}** over "
              f"{len(aucs)} folds\n")
        out["grouped_cv"] = {"folds": folds, "mean_auc": mean_auc}

        order = np.argsort(-np.abs(w[:-1]))
        print("## What it leans on (standardised weights, biggest first)\n")
        for i in order[:10]:
            print(f"- `{FEATURES[i]}` {w[i]:+.3f}")
        print()
        out["weights"] = {FEATURES[i]: float(w[i]) for i in range(len(FEATURES))}

        print("## The verdict this experiment supports\n")
        print(f"The ranker separates his drops from his dismissals on held-out "
              f"songs at AUC {_num(a_te)} (grouped-CV mean "
              f"{_num(mean_auc)}). It CANNOT "
              f"recover the {rule_missed} positives the rules never proposed. "
              f"It stays a side experiment: nothing in spectra/ imports this "
              f"file, and it writes no model.\n")

        if args.json:
            Path(args.json).write_text(json.dumps(out, indent=1, default=str),
                                       encoding="utf-8")
            print(f"wrote {args.json}")
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
