"""THE PER-EDIT LOG (spectra/services/drop_edit_log.py) — one record per
drop edit of his, before and after, written from the one choke point every
edit goes through.

The Admiral approved it FIRST of the five drop-training proposals
(2026-11-29, proposal 3: "Add a per-edit log first — record each of his drop
edits going forward"), because the store keeps only a last-write `at` per
override and the previous training pass had to infer history from it.

What these hold: that an edit through `drop_sequences.apply_edit` lands in
the log whatever surface made it; that the record carries the before AND
the after (including the detector's own snapshot that rides inside the
override); that an edit which changes nothing of his writes nothing; that
the log never fails an edit; and that it is bounded.
"""
from __future__ import annotations

import json

import pytest

import drop_synth

URI = "spotify:track:dropsynth1"


@pytest.fixture(autouse=True)
def _shapes(tmp_path, monkeypatch):
    from spectra import config as scfg
    monkeypatch.setattr(scfg, "AUDIO_SHAPES_DIR", tmp_path / "audio_shapes")
    drop_synth.reset_index()
    yield
    drop_synth.reset_index()


def _song():
    from spectra import config as scfg
    from spectra.services import drop_sequences
    drop_synth.one_drop_song(scfg.AUDIO_SHAPES_DIR, URI)
    drop_sequences.ensure_detected(URI)
    return drop_sequences.view(URI)["sequences"][0]["key"]


def test_a_confirm_is_recorded_with_before_and_after():
    from spectra.services import drop_edit_log, drop_sequences
    key = _song()
    assert drop_edit_log.all_entries() == []
    drop_sequences.apply_edit(URI, "confirm", key=key)
    entries = drop_edit_log.all_entries()
    assert len(entries) == 1
    e = entries[0]
    assert e["uri"] == URI and e["op"] == "confirm" and e["key"] == key
    assert e["kind"] == "override" and e["action"] == "created"
    assert e["before"] is None
    assert e["after"]["state"] == "confirmed"
    # the detector's own proposal rides inside the override, so one entry
    # is self-contained: what it had proposed and what he made of it
    assert set(e["after"]["detected"]) >= {"drop_ms", "lull_ms", "charge_ms", "tier"}
    assert "state" in e["changed"]
    assert e["at"] > 0


def test_a_second_edit_of_the_same_sequence_is_its_own_entry_with_the_change():
    from spectra.services import drop_edit_log, drop_sequences
    key = _song()
    drop_sequences.apply_edit(URI, "confirm", key=key)
    before_lull = drop_sequences.view(URI)["sequences"][0]["lull_ms"]
    drop_sequences.apply_edit(URI, "handles", key=key,
                              handles={"lull": before_lull - 700})
    entries = drop_edit_log.all_entries()
    assert len(entries) == 2
    second = entries[1]
    assert second["op"] == "handles" and second["action"] == "changed"
    assert "lull_ms" not in second["before"]      # it was automatic until now
    assert second["after"]["lull_ms"] == before_lull - 700
    assert "lull_ms" in second["changed"]


def test_an_added_sequence_is_recorded_as_added():
    from spectra.services import drop_edit_log, drop_sequences
    _song()
    res = drop_sequences.apply_edit(URI, "add", drop_ms=70_000)
    entries = drop_edit_log.all_entries()
    assert len(entries) == 1
    assert entries[0]["kind"] == "added" and entries[0]["action"] == "created"
    assert entries[0]["key"] == res.result
    assert entries[0]["after"]["drop_ms"] == 70_000


def test_removing_an_added_sequence_is_recorded_as_removed():
    from spectra.services import drop_edit_log, drop_sequences
    _song()
    key = drop_sequences.apply_edit(URI, "add", drop_ms=70_000).result
    drop_sequences.apply_edit(URI, "remove", key=key)
    last = drop_edit_log.all_entries()[-1]
    assert last["action"] == "removed" and last["kind"] == "added"
    assert last["after"] is None and last["before"]["drop_ms"] == 70_000


def test_an_edit_that_changes_nothing_of_his_writes_nothing():
    from spectra.services import drop_edit_log, drop_sequences
    key = _song()
    # reverting a sequence that was never edited leaves his edits as they
    # were — nothing of his changed, so there is nothing to record
    drop_sequences.apply_edit(URI, "revert", key=key)
    assert drop_edit_log.all_entries() == []


def test_the_log_never_fails_an_edit(monkeypatch):
    from spectra.services import drop_edit_log, drop_sequences
    key = _song()

    def boom(*_a, **_kw):
        raise OSError("disk is gone")
    monkeypatch.setattr(drop_edit_log, "_write", boom)
    # the edit still applies and still returns its undo pair
    res = drop_sequences.apply_edit(URI, "confirm", key=key)
    assert res.after["overrides"][key]["state"] == "confirmed"
    assert drop_sequences.view(URI)["sequences"][0]["state"] == "confirmed"


def test_the_log_is_bounded_oldest_first(monkeypatch):
    from spectra.services import drop_edit_log
    monkeypatch.setattr(drop_edit_log, "MAX_ENTRIES", 3)
    for i in range(5):
        drop_edit_log.record(URI, f"op{i}",
                             {"overrides": {}, "added": []},
                             {"overrides": {"drop:1": {"n": i}}, "added": []})
    entries = drop_edit_log.all_entries()
    assert len(entries) == 3
    assert [e["op"] for e in entries] == ["op2", "op3", "op4"]


def test_load_is_most_recent_first_and_summary_counts_songs():
    from spectra.services import drop_edit_log
    for i, uri in enumerate(("spotify:track:a", "spotify:track:b")):
        drop_edit_log.record(uri, f"op{i}", {"overrides": {}, "added": []},
                             {"overrides": {"drop:1": {"n": i}}, "added": []},
                             at_ms=1000 + i)
    assert [e["op"] for e in drop_edit_log.load()] == ["op1", "op0"]
    assert drop_edit_log.for_uri("spotify:track:a")[0]["op"] == "op0"
    s = drop_edit_log.summary()
    assert (s["entries"], s["songs"], s["first_at"], s["last_at"]) == (2, 2, 1000, 1001)


def test_an_unreadable_log_reads_as_empty_and_is_replaced():
    from spectra import config as scfg
    from spectra.services import drop_edit_log
    scfg.DROP_EDIT_LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    scfg.DROP_EDIT_LOG_FILE.write_text("{not json", encoding="utf-8")
    assert drop_edit_log.all_entries() == []
    drop_edit_log.record(URI, "confirm", {"overrides": {}, "added": []},
                         {"overrides": {"drop:1": {"state": "confirmed"}}, "added": []})
    assert len(json.loads(scfg.DROP_EDIT_LOG_FILE.read_text(encoding="utf-8"))) == 1


def test_diff_is_pure_and_names_only_the_changed_fields():
    from spectra.services import drop_edit_log
    before = {"overrides": {"drop:1": {"state": "confirmed", "lull_ms": 10}}, "added": []}
    after = {"overrides": {"drop:1": {"state": "confirmed", "lull_ms": 20},
                           "drop:2": {"state": "dismissed"}}, "added": []}
    out = drop_edit_log.diff(before, after)
    assert [(d["key"], d["action"], d["changed"]) for d in out] == [
        ("drop:1", "changed", ["lull_ms"]),
        ("drop:2", "created", ["state"]),
    ]
    assert drop_edit_log.diff(before, before) == []
