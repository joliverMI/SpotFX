"""scripts/apply_retuned_drops.py's per-song write and its verification
(b60e2038's finding: `drop_sequences._lock` is process-local, so a
conflicting write from `spectra.service` landing between this script's own
read and write can be lost silently, and the old verification tested "did
anything change" rather than "did our own write corrupt anything").

`apply_one_song`'s retry/refuse behaviour is proved against the REAL
`drop_sequences` store (isolated per test by conftest's
`_isolated_drop_sequences`) — never his storage. `verify_run` never touches
storage, so its tests use synthetic dicts straight through.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

URI = "spotify:track:applyretune1"


def _script():
    sys.path.insert(0, str(ROOT / "scripts"))
    import apply_retuned_drops as script
    return script


def _detected(stamp: str, drop_ms: int = 40000) -> dict:
    return {"uri": URI, "detector_version": "3", "stamp": stamp,
            "sequences": [{"drop_ms": drop_ms, "lull_ms": drop_ms - 4000,
                           "charge_ms": drop_ms - 9000, "tier": "confident",
                           "score": 1.2}],
            "excluded": []}


def _seed(detected: dict) -> None:
    from spectra.services import drop_sequences as ds

    def fn(entry):
        entry["detected"] = detected
        return True
    ds._mutate(URI, fn)


# ── apply_one_song: the write and the race ──────────────────────────────────

def test_writes_the_retuned_detection_when_nothing_else_touched_the_store():
    script = _script()
    from spectra import config as scfg
    from spectra.services import drop_sequences as ds
    _seed(_detected("before"))

    c = {"detected": _detected("after", drop_ms=41000), "stamp": "after"}
    res = script.apply_one_song(URI, c, scfg.DROP_SEQUENCES_FILE)

    assert res.outcome == "wrote"
    assert res.pre_edits == res.post_edits == {"overrides": {}, "added": []}
    stored = ds.stored(URI)["detected"]
    assert stored["stamp"] == "after"
    assert stored["sequences"][0]["drop_ms"] == 41000


def test_refuses_a_song_that_gained_an_edit_of_his_and_leaves_it_untouched():
    script = _script()
    from spectra import config as scfg
    from spectra.services import drop_sequences as ds
    _seed(_detected("before"))

    def gain_edit(entry):
        entry["overrides"] = {"drop:40000": {"state": "confirmed"}}
        return True
    ds._mutate(URI, gain_edit)

    c = {"detected": _detected("after"), "stamp": "after"}
    res = script.apply_one_song(URI, c, scfg.DROP_SEQUENCES_FILE)

    assert res.outcome == "refused"
    assert ds.stored(URI)["detected"]["stamp"] == "before"


def test_a_single_conflicting_write_is_retried_and_then_succeeds(monkeypatch):
    script = _script()
    from spectra import config as scfg
    from spectra.services import drop_sequences as ds
    _seed(_detected("before"))

    real_stat = script._file_stat_tuple
    calls = {"n": 0}

    def flaky(path):
        calls["n"] += 1
        # the one time this fires is the first attempt's in-closure
        # re-stat — simulating another process's write landing between
        # this call's own pre-call stat and that re-stat
        if calls["n"] == 2:
            return ("conflict-marker",)
        return real_stat(path)

    monkeypatch.setattr(script, "_file_stat_tuple", flaky)
    c = {"detected": _detected("after"), "stamp": "after"}
    res = script.apply_one_song(URI, c, scfg.DROP_SEQUENCES_FILE)

    assert res.outcome == "wrote"
    assert ds.stored(URI)["detected"]["stamp"] == "after"


def test_a_store_that_keeps_changing_is_skipped_after_the_retry_limit(monkeypatch):
    script = _script()
    from spectra import config as scfg
    from spectra.services import drop_sequences as ds
    _seed(_detected("before"))

    # every stat looks different from the one before it, forever
    monkeypatch.setattr(script, "_file_stat_tuple", lambda path: (object(),))
    c = {"detected": _detected("after"), "stamp": "after"}
    res = script.apply_one_song(URI, c, scfg.DROP_SEQUENCES_FILE, retries=2)

    assert res.outcome == "conflict"
    assert ds.stored(URI)["detected"]["stamp"] == "before"


# ── verify_run: the predicate the check must actually hold ─────────────────

def test_verify_run_passes_an_unrelated_songs_change_as_his_own_legitimate_edit():
    script = _script()
    results = {"songA": script.SongWriteResult(
        "wrote", {"overrides": {}, "added": []}, {"overrides": {}, "added": []})}
    before = {"songA": {"overrides": {}, "added": []},
              "songB": {"overrides": {}, "added": []}}
    after = {"songA": {"overrides": {}, "added": []},
             "songB": {"overrides": {"drop:500": {"state": "confirmed"}}, "added": []}}

    v = script.verify_run(before, after, results, edited=[])

    assert v.corrupted == []
    assert v.drifted == ["songB"]


def test_verify_run_fails_when_a_written_songs_own_edits_were_altered():
    script = _script()
    pre = {"overrides": {}, "added": []}
    post = {"overrides": {"drop:500": {"state": "confirmed"}}, "added": []}
    results = {"songA": script.SongWriteResult("wrote", pre, post)}
    before = {"songA": {"overrides": {}, "added": []}}
    after = {"songA": {"overrides": {"drop:500": {"state": "confirmed"}}, "added": []}}

    v = script.verify_run(before, after, results, edited=[])

    assert v.corrupted == ["songA"]
    assert v.drifted == []
