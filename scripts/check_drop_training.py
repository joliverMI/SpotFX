#!/usr/bin/env python3
"""THE RETUNE, PROVED ON HELD-OUT SONGS — baseline against retune on his own
drop edits (the Admiral, 2026-11-29, proposals 1 and 4; his earlier standing
word, 2026-11-10: "see how good the new model is before deciding on
overwriting ... a side-by-side scored comparison on songs he edited comes
before anything goes live").

READ-ONLY against the live checkout's storage (default /home/javi/SpotFX,
override with --live-root). Every file this run reads is COPIED into a
throwaway temp directory and every store it touches is repointed at that
copy first — the scripts/check_drop_detector.py isolation shape. Nothing is
written to his storage, no unit is restarted, no setting is changed.

WHAT IT DOES

  1. Reads his drop store and builds the labelled set: confirmed, dismissed
     and added sequences, with the detector's own proposal snapshotted
     beside his final values (spectra/services/drop_training.py).
  2. Runs the detector over every edited song TWICE from ONE analysis — at
     `drop_tuning.BASELINE` and at `drop_tuning.TUNED` — and prints both
     score tables side by side.
  3. Reports it FOUR ways (spectra/services/drop_training.py's own split
     note):

     REFIT K-FOLD — the primary measure, and the one the exit code reads.
     Per fold: the genre bar is CHOSEN AFRESH on that fold's train songs
     and then scored on its held-out songs, and the held-out scores are
     summed. Every label is counted exactly once and none of them was ever
     seen by the choice that scored it. This is the only number here that
     is out of sample with respect to the TUNING ITSELF — a plain k-fold
     over a fixed tuning is not, because the tuning was chosen on some of
     the songs it then scores.

     the 60/40 held-out half — the fixed cut the sweep chose on, scored on
     the half the sweep never read. Honest, and THIN: with 80 edited songs
     and a minority signal carried by 45 labels, one cut left only 5 of
     those in the test half.

     the 60/40 train half — where the numbers were chosen. In sample by
     construction; printed so the gap between the two is visible.

     the temporal view — the most recently edited songs held out.

  4. `--sweep` tries each lever's candidate values ON THE 60/40 TRAIN HALF
     ONLY and prints what that half would choose, so the numbers in
     `drop_tuning.TUNED` are traceable to a measurement rather than to
     taste. No held-out song is read during a sweep.

Exits non-zero when the retune is WORSE than baseline on the refit k-fold,
unless `--no-require-held-out-gain`: this script is the gate the retune has
to pass, not a report that always succeeds.

Run from repo root:
  .venv/bin/python scripts/check_drop_training.py
  .venv/bin/python scripts/check_drop_training.py --sweep
  .venv/bin/python scripts/check_drop_training.py --json out.json
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _drop_offline as offline           # noqa: E402

# Each lever's candidate values for --sweep, tried one lever at a time from
# the BASELINE plus that lever's own PREREQUISITES. The prerequisites matter:
# `no_charge_score_floor` does nothing in a tuning whose `no_charge_genres`
# is empty, and `predrop_lead_width_ms` does nothing without a target, so a
# sweep from the bare baseline would report both as inert whatever value it
# tried. Coarse on purpose: 80 edited songs is enough to choose between a
# handful of rule shapes and nowhere near enough to fit a curve.
#   lever -> (candidate values, the fields that must be set for it to act)
SWEEP: dict[str, tuple[list, dict]] = {
    "lull_ring_beats": ([3.0, 3.25, 3.5, 3.75, 3.9], {}),
    "lull_blob_back_beats": ([3.0, 4.0, 6.0, 8.0], {}),
    "lull_bias_beats": ([0.0, 0.5, 1.0, 1.5], {}),
    "no_charge_score_floor": ([None, 0.04, 0.07, 0.10, 0.13, 0.16, 0.22, 0.30,
                               0.45, float("inf")],
                              {"no_charge_genres": "LATIN"}),
    "predrop_lead_target_ms": ([None, 700, 850, 1000, 1400], {}),
    "predrop_lead_width_ms": ([450, 900, 1800], {"predrop_lead_target_ms": 850}),
}

ROWS = [
    ("detection F1", "f1", "pct"),
    ("  found of positives", "found", "of_positive"),
    ("  false on dismissed", "false", "of_negative"),
    ("lull within 1 beat", "lull_within_1_beat", "pct"),
    ("  median error (beats)", "lull_median_beats", "num"),
    ("  of the ones he MOVED", "lull_moved_within_1_beat", "pct"),
    ("  of the ones he left", "lull_unmoved_within_1_beat", "pct"),
    ("charge presence (accuracy)", "charge_accuracy", "pct"),
    ("  charge edits left for him", "charge_edits_left", "of_charge"),
    ("  balanced (minority-weighted)", "charge_balanced", "pct"),
    ("  he wants none, got none", "charge_off_rate", "pct"),
    ("  he wants one, got one", "charge_on_rate", "pct"),
    ("charge within 2 beats", "charge_within_2_beats", "pct"),
    ("pre-drop found", "pre_drop_found_rate", "pct"),
    ("  lead within 500 ms", "pre_drop_within_500ms", "pct"),
    ("  median lead error (ms)", "pre_drop_median_err_ms", "num"),
    ("HEADLINE", "headline", "pct"),
]


def _fmt(value, how: str, tot: dict) -> str:
    if value is None:
        return "—"
    if how == "pct":
        return f"{value * 100:.1f}%"
    if how == "num":
        return f"{value:g}"
    if how == "of_positive":
        return f"{value} of {tot.get('labels_positive')}"
    if how == "of_negative":
        return f"{value} of {tot.get('labels_negative')}"
    if how == "of_charge":
        return f"{value} of {tot.get('charge_decisions')}"
    return str(value)


def print_table(title: str, base: dict, tuned: dict) -> None:
    print(f"### {title}\n")
    print("| measure | baseline | retuned | change |")
    print("|---|---|---|---|")
    for label, key, how in ROWS:
        b, t = base.get(key), tuned.get(key)
        delta = "—"
        if isinstance(b, (int, float)) and isinstance(t, (int, float)):
            d = t - b
            if how == "pct":
                delta = f"{d * 100:+.1f} pts"
            else:
                delta = f"{d:+g}"
        print(f"| {label} | {_fmt(b, how, base)} | {_fmt(t, how, tuned)} | {delta} |")
    print()


def run(uris: list[str], songs: dict, tuning, thresholds: tuple[float, float, float]):
    """{uri: SongScore} for one tuning over these songs, reusing the one
    memoised analysis per song."""
    from spectra.services import drop_detector, drop_training
    confident, suggested, floor = thresholds
    out = {}
    for uri in uris:
        try:
            analysis = drop_detector.analyse(uri)
        except drop_detector.Unavailable:
            continue
        det = drop_detector.detect(analysis, confident_score=confident,
                                  suggested_score=suggested, drop_floor=floor,
                                  tuning=tuning)
        out[uri] = drop_training.score_song(songs[uri], det)
    return out


def summed(scores: dict, uris: list[str]) -> dict:
    from spectra.services import drop_training
    return drop_training.with_headline(
        drop_training.totals([scores[u] for u in uris if u in scores]))


def sweep(train: list[str], songs: dict, base, thresholds) -> dict:
    """Each lever's best value ON THE TRAIN HALF, one lever at a time from
    the baseline plus that lever's prerequisites. Prints every value's
    whole component row, so a lever that moves the headline by trading one
    measure for another is visible and not just ranked."""
    from spectra.services import drop_tuning
    chosen = {}
    print("## The sweep (TRAIN half only — the test half is not read here)\n")
    for lever, (values, prereq) in SWEEP.items():
        fixed = {k: (drop_tuning.LATIN_URBAN_GENRES if v == "LATIN" else v)
                 for k, v in prereq.items()}
        print(f"### {lever}" + (f" (with {', '.join(fixed)} set)" if fixed else "") + "\n")
        print("| value | headline | detection F1 | lull ≤1 beat | charge accuracy "
              "| charge edits left | balanced | none→none | one→one | pre-drop score |")
        print("|---|---|---|---|---|---|---|---|---|---|")
        best, best_h = None, None
        for value in values:
            cand = base.with_(**fixed, **{lever: value})
            if lever == "lull_ring_beats" and value >= cand.lull_blob_back_beats:
                continue       # the dead-third-branch bound (drop_tuning.py)
            tot = summed(run(train, songs, cand, thresholds), train)
            h = tot.get("headline")
            print(f"| {value} | {_fmt(h, 'pct', tot)} | {_fmt(tot.get('f1'), 'pct', tot)} "
                  f"| {_fmt(tot.get('lull_within_1_beat'), 'pct', tot)} "
                  f"| {_fmt(tot.get('charge_accuracy'), 'pct', tot)} "
                  f"| {_fmt(tot.get('charge_edits_left'), 'of_charge', tot)} "
                  f"| {_fmt(tot.get('charge_balanced'), 'pct', tot)} "
                  f"| {_fmt(tot.get('charge_off_rate'), 'pct', tot)} "
                  f"| {_fmt(tot.get('charge_on_rate'), 'pct', tot)} "
                  f"| {_fmt(tot.get('pre_drop_score'), 'pct', tot)} |")
            if h is not None and (best_h is None or h > best_h):
                best, best_h = value, h
        chosen[lever] = best
        print(f"\ntrain chooses **{lever} = {best}** (headline {best_h})\n")
    combined = base.with_(
        no_charge_genres=drop_tuning.LATIN_URBAN_GENRES,
        **{k: v for k, v in chosen.items() if v is not None})
    tot = summed(run(train, songs, combined, thresholds), train)
    print(f"All of the train's choices together, on train: "
          f"headline {tot.get('headline')} — `{chosen}`\n")
    print("Compare with what ships (drop_tuning.TUNED); a lever whose train "
          "choice is not in TUNED is named in data/drop-training/report.md "
          "with the reason.\n")
    return chosen


def refit_kfold(folds, songs: dict, base, thresholds, grid: list, lever: str):
    """THE PRIMARY MEASURE. Per fold: choose `lever` on the fold's TRAIN
    songs from `grid`, score that choice on the fold's HELD-OUT songs, and
    collect both the baseline and the chosen scores. Returns
    (per-fold rows, summed baseline, summed chosen).

    Why this and not a plain k-fold over a fixed tuning: the shipped value
    was chosen on 49 of these 80 songs, so scoring it over all 80 counts
    49 songs in sample. Here the choice is remade inside each fold and
    never sees the songs it is scored on, so the summed held-out score is
    out of sample with respect to the tuning itself."""
    from spectra.services import drop_training, drop_tuning
    rows, base_scores, pick_scores = [], {}, {}
    for k, (train, held) in enumerate(folds):
        best, best_h = None, None
        for value in grid:
            cand = base.with_(no_charge_genres=drop_tuning.LATIN_URBAN_GENRES,
                              **{lever: value})
            h = summed(run(train, songs, cand, thresholds), train).get("headline")
            if h is not None and (best_h is None or h > best_h):
                best, best_h = value, h
        chosen = base.with_(no_charge_genres=drop_tuning.LATIN_URBAN_GENRES,
                            **{lever: best})
        b = run(held, songs, base, thresholds)
        c = run(held, songs, chosen, thresholds)
        base_scores.update(b)
        pick_scores.update(c)
        bt, ct = summed(b, held), summed(c, held)
        rows.append({"fold": k, "songs": len(held), "chose": best,
                     "train_headline": best_h,
                     "baseline": bt, "chosen": ct})
    all_held = [u for _tr, h in folds for u in h]
    _ = drop_training
    return rows, summed(base_scores, all_held), summed(pick_scores, all_held)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--live-root", default="/home/javi/SpotFX")
    ap.add_argument("--test-share", type=float, default=0.4)
    ap.add_argument("--folds", type=int, default=5,
                    help="grouped k-fold: how many folds (the primary measure)")
    ap.add_argument("--sweep", action="store_true",
                    help="try each lever's values on the TRAIN half")
    ap.add_argument("--json", help="write the whole result to this file")
    ap.add_argument("--confident", type=float, default=None)
    ap.add_argument("--suggested", type=float, default=None)
    ap.add_argument("--floor", type=float, default=None)
    ap.add_argument("--no-require-held-out-gain", action="store_true",
                    help="report without failing when the retune loses")
    args = ap.parse_args()

    live_root = Path(args.live_root)
    store_path = offline.store_path(live_root)
    store = offline.read_store(live_root)

    tmp = Path(tempfile.mkdtemp(prefix="check_drop_training_"))
    try:
        from spectra.services import drop_training
        songs = drop_training.labelled_songs(store)
        have = offline.isolate(live_root, tmp, list(songs))
        offline.hold_every_analysis(len(songs))
        from spectra.services import drop_tuning
        thresholds = offline.room_thresholds(args.confident, args.suggested, args.floor)
        songs = {u: labs for u, labs in songs.items() if u in have}
        train, test = drop_training.split_songs(songs, test_share=args.test_share)
        t_train, t_test = drop_training.temporal_split(songs, test_share=args.test_share)
        folds = drop_training.grouped_folds(songs, folds=args.folds)

        n_lab = sum(len(v) for v in songs.values())
        print("# Training the drop detector on his edits — baseline vs retune\n")
        print(f"- store: `{store_path}` (read-only; isolated copy in a temp dir)")
        print(f"- edited songs with audio: **{len(songs)}**, labels **{n_lab}** "
              f"({sum(1 for v in songs.values() for lab in v if lab.positive)} positive, "
              f"{sum(1 for v in songs.values() for lab in v if lab.negative)} negative)")
        print(f"- thresholds (his room's): confident {thresholds[0]}, "
              f"suggested {thresholds[1]}, energy floor {thresholds[2]}")
        print(f"- grouped {len(folds)}-fold: every song held out exactly once "
              f"(held-out sizes {[len(h) for _, h in folds]})")
        print(f"- the fixed 60/40 cut (the sweep's wall): train "
              f"**{len(train)}** songs, test **{len(test)}** songs")
        print(f"- what the retune changes: "
              f"`{drop_tuning.TUNED.differs_from(drop_tuning.BASELINE)}`\n")

        if args.sweep:
            sweep(train, songs, drop_tuning.BASELINE, thresholds)

        base_scores = run(list(songs), songs, drop_tuning.BASELINE, thresholds)
        tuned_scores = run(list(songs), songs, drop_tuning.TUNED, thresholds)
        out = {"songs": len(songs), "labels": n_lab,
               "train": train, "test": test,
               "thresholds": {"confident": thresholds[0], "suggested": thresholds[1],
                              "floor": thresholds[2]},
               "tuning_diff": {k: [str(a), str(b)] for k, (a, b) in
                               drop_tuning.TUNED.differs_from(drop_tuning.BASELINE).items()},
               "tables": {}}
        print("## The primary measure — refit k-fold\n")
        grid = SWEEP["no_charge_score_floor"][0]
        fold_rows, kb, kc = refit_kfold(folds, songs, drop_tuning.BASELINE,
                                        thresholds, grid, "no_charge_score_floor")
        print("| fold | held-out songs | its train chose | baseline headline "
              "| its choice, held out | charge edits left: baseline → chosen |")
        print("|---|---|---|---|---|---|")
        for r in fold_rows:
            b, c = r["baseline"], r["chosen"]
            print(f"| {r['fold']} | {r['songs']} | {r['chose']} "
                  f"| {_fmt(b.get('headline'), 'pct', b)} "
                  f"| {_fmt(c.get('headline'), 'pct', c)} "
                  f"| {b.get('charge_edits_left')} → {c.get('charge_edits_left')} "
                  f"of {b.get('charge_decisions')} |")
        print()
        print_table("REFIT K-FOLD, summed — every label out of sample "
                    f"({sum(r['songs'] for r in fold_rows)} songs)", kb, kc)
        out["refit_kfold"] = {
            "folds": [{k: v for k, v in r.items() if k != "baseline" and k != "chosen"}
                      | {"baseline": r["baseline"], "chosen": r["chosen"]}
                      for r in fold_rows],
            "baseline": kb, "chosen": kc, "grid": [str(v) for v in grid]}

        print("## The other views — what SHIPS (drop_tuning.TUNED) against baseline\n")
        for name, uris in (("the 60/40 held-out half", test),
                           ("the 60/40 train half (where the numbers were chosen)",
                            train),
                           ("all edited songs", list(songs)),
                           ("temporal held-out (newest edits)", t_test)):
            b, t = summed(base_scores, uris), summed(tuned_scores, uris)
            print_table(f"{name} — {len(uris)} songs", b, t)
            out["tables"][name] = {"songs": uris, "baseline": b, "retuned": t}
        out["temporal_split"] = {"train": t_train, "test": t_test}
        out["folds"] = [{"train": tr, "held_out": h} for tr, h in folds]

        if args.json:
            Path(args.json).write_text(json.dumps(out, indent=1, default=str),
                                       encoding="utf-8")
            print(f"wrote {args.json}\n")

        hb, ht = kb.get("headline"), kc.get("headline")
        if hb is None or ht is None:
            print("FAILED: the refit k-fold scored nothing")
            return 1
        print(f"OUT OF SAMPLE (refit {len(fold_rows)}-fold, every label scored by a "
              f"choice that never saw it): headline baseline {hb}, retuned {ht} "
              f"({(ht - hb) * 100:+.2f} pts); charge edits left for him "
              f"{kb.get('charge_edits_left')} → {kc.get('charge_edits_left')} of "
              f"{kb.get('charge_decisions')}\n")
        thin = out["tables"]["the 60/40 held-out half"]
        print(f"The single 60/40 held-out half, for comparison: headline "
              f"{thin['baseline'].get('headline')} → {thin['retuned'].get('headline')}, "
              f"charge edits {thin['baseline'].get('charge_edits_left')} → "
              f"{thin['retuned'].get('charge_edits_left')} of "
              f"{thin['baseline'].get('charge_decisions')} — only "
              f"{thin['baseline'].get('charge_off_labels')} of the 45 charge-off "
              f"labels land in that half, which is why the refit k-fold decides.\n")
        if ht < hb and not args.no_require_held_out_gain:
            print("FAILED: the retune is WORSE than baseline out of sample")
            return 1
        print("OK: the retune is at least as good as baseline out of sample.")
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
