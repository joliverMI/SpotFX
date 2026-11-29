# Training the drop detector on his edits

The Admiral, 2026-11-29: "Have dj go with the five proposals and implement
the changes on unedited songs and make a Playlist of the qualifying songs."
Standing before that, 2026-11-10: see how good the new model is before
deciding on overwriting; his edited sequences count as approved in full,
untouched ones are neutral; **drop sequences only**; a side-by-side scored
comparison on songs he edited comes before anything goes live.

The inventory this is built on:
`/home/javi/fleet-spotfx/data/drop-edits-inventory/report.md`. The run's own
results: `/home/javi/fleet-spotfx/data/drop-training/report.md`.

## What the five approved proposals became

| his proposal | where it lives |
|---|---|
| 1. Retune the detection rules from his edits, plus genre defaults including a genre "no charge" default | `spectra/services/drop_tuning.py` (`Tuning`, `BASELINE`, `TUNED`), threaded through `drop_detector.place_lull` / `place_charge` / `detect` and `predrop_detector.spike` / `intro`; genres from `spectra/services/song_genres.py` |
| 2. A learned ranker only as a side experiment, never the live path | `scripts/experiment_drop_ranker.py` — nothing under `spectra/` imports it and it writes no model |
| 3. A per-edit log first | `spectra/services/drop_edit_log.py`, appended from `drop_sequences.apply_edit` |
| 4. A train/test split to prove the retune on held-out edits | `spectra/services/drop_training.py` + `scripts/check_drop_training.py` |
| 5. Retire the hand-trigger accuracy check | `drop_scoring.py`, `testbed_drop_reference.py`, `scripts/check_drop_detector.py`, `scripts/check_drop_floor.py` and the Drops lane's four-song table are GONE |
| apply to unedited songs only | `scripts/apply_retuned_drops.py`, dry-run by default |

## The one rule that can never break

**A song with ANY edit of his is never touched by the apply path.** The
predicate is `drop_training.has_his_edits` and it is deliberately WIDER
than "has a training label": any override at all (a confirm, a dismissal, a
dragged handle, a part switched on or off, a `mine:` pre-drop of one of his
own drops, a half-edit with no state) or any added sequence. A `mine:`
override carries no label but is still a song he has touched.

`scripts/apply_retuned_drops.py` counts the skipped songs, re-checks the
predicate immediately before each write — aborting that one write,
untouched, on a conflicting concurrent write or a newly-landed edit of
his — and afterwards verifies two things, each a real failure: no song it
wrote had its own `overrides`/`added` altered across that write, and no
song that carried an edit of his at the start carries none at the end.
Any other song changing during the run — his own edit landing elsewhere,
or on a written song strictly after its own clean write — is not a
failure. It writes only the `detected` block, which the store's own
contract calls a regenerable cache.

## What the retune actually changed, and what it did not

Measured by `scripts/check_drop_training.py` over his 268 labels on 80
edited songs, out of sample (refit 5-fold: the genre bar is chosen afresh
on each fold's train songs and scored on its held-out songs, so no label is
ever scored by a choice that saw it).

**SHIPPED — the genre "no charge" default**, `no_charge_genres` +
`no_charge_score_floor=0.10`. On reggaeton / Latin trap a build must clear a
raised bar before a charge is placed at all, and a sequence with no build
gets none instead of the "10 beats before" fallback. Out of sample it gets
20% of his charge-OFF sequences right where the rules got 0% — they always
place a charge — while still placing one on 93.5% of the sequences where he
kept it: charge-presence accuracy 72.3% → 73.6%, **two fewer charge edits
left for him per 148 charge decisions.** Four of the five folds chose 0.10
independently; the fifth chose 0.07.

**BUILT, MEASURED, LEFT OFF — the lull** (`lull_ring_beats`,
`lull_blob_back_beats`, `lull_bias_beats`). Every value tried was worse than
the shipped rule. The reason is in the data: the rule is within a beat on
22% of the lulls he MOVED and on 100% of the ~130 he LEFT ALONE, and no
setting lifts the first without breaking the second (a flat one-beat-earlier
bias takes that 100% to 10%). His lull moves are real; this rule's shape
cannot express them.

**BUILT, MEASURED, LEFT OFF — the pre-drop lead** (`predrop_lead_target_ms`).
It works: a target of 850 ms moves 12 of the 63 pre-drops the rules propose
on his edited songs, always to a shorter lead. It cannot be *shown* to help
— only 43 of his sequences carry a hand-placed pre-drop, the rules propose a
sequence at all for 18 of those and find a pre-drop on 7, and seven samples
cannot support a number. The measurement found where the real gap is: even
after re-ranking, the long vocal-intro leads stay long (4.0 s → 3.9 s,
3.4 s → 3.1 s) because no PASSING entry sits near 850 ms. **The problem is
pre-drop recall — the two rules' own thresholds — not which candidate wins.**

**UNCHANGED BY DESIGN — the drop moment.** Only 12 of 233 overrides moved it
and 9 of those by under two beats. Nothing in the retune touches drop
candidacy, so detection precision/recall and F1 are identical either way.

## Two traps in measuring this

**Balanced accuracy is the wrong objective for the charge.** He keeps the
charge about three times as often as he switches it off, so balanced
accuracy weights each switch-off three times as heavily and ranks a blanket
"never place a charge on these genres" above the rules — while the plain
count says that blanket default leaves him MORE charge edits, not fewer. The
first sweep run chose floor 0.45 on balanced accuracy; on the plain count
0.45 is a loss and 0.10 is the win. `drop_training.headline` uses the plain
accuracy for exactly this reason, and `charge_balanced` stays in the table
so the minority class is never invisible.
`tests/test_drop_training.py::test_the_headline_uses_plain_charge_accuracy_not_balanced`
holds it.

**One 60/40 split cannot prove a minority signal on 80 songs.** The single
deterministic cut left 5 of the 45 charge-off labels in the test half, where
a two-sequence difference swamps the measurement (it reads −0.9 pts). Refit
k-fold is the primary measure for that reason, and a plain k-fold over a
FIXED tuning would not have fixed it: with nothing refitted per fold, the
union of the held-out sets is just "all songs", including the ones that
chose the number.

## A sweep lever needs its prerequisites

`no_charge_score_floor` does nothing in a tuning whose `no_charge_genres` is
empty, and `predrop_lead_width_ms` does nothing without a target. A sweep
from the bare baseline reports both as inert at every value — it did, on the
first run. `SWEEP` in `scripts/check_drop_training.py` carries each lever's
prerequisite fields with it.

## The ring window is bounded by the look-back

`place_lull`'s third branch (one beat before a long fade ends) is only
reachable while `lull_ring_beats < lull_blob_back_beats`: the "rings on"
distance is measured by a look-back of that many beats, so a ring window at
or past it makes every lull land on the look-back cap — a blunt "always N
beats back" instead of the rule. `tests/test_drop_tuning.py` holds the
bound.

## The per-edit log

`storage/spectra/drop_edit_log.json`, one record per override or added
sequence that an edit actually changed: `at`, `uri`, `op`, `key`, `kind`,
`action`, the changed field names, and the whole record before and after
(the detector's own snapshot rides inside it, so an entry is
self-contained). Appended from `drop_sequences.apply_edit`, which is the one
choke point the Timeline, Sonic and Home's Drops panel all go through.

It **never fails an edit**: every write is wrapped, because losing the audit
trail of an edit is a far smaller harm than refusing the edit itself. It is
bounded to `MAX_ENTRIES` oldest-first. Nothing renders it today and nothing
reads it back into the store — it exists so the NEXT training pass has real
history instead of the last-write `at` this pass had to work from.

## Deploying a retune

Bumping `DETECTOR_VERSION` makes every stored detection stale, so each song
re-detects on its next play and his overrides are untouched (re-detection
never reads or writes them). That is slow by design — 1,200 songs one play
at a time — which is why `scripts/apply_retuned_drops.py` exists: it writes
the retuned detection for the unedited songs now, so the change is audible
on a song before he happens to play it twice.

**Merging is not deploying.** The live `spectra.service` keeps running the
code it was started with, so until it restarts, a newly played song still
gets BASELINE detections while the stored ones are retuned. A restart
re-activates the live room if SPECTRA owns it (`AGENTS.md`'s safety rules),
so it is his call and never an automatic part of applying.
