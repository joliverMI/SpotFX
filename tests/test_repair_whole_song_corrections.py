"""scripts/repair_whole_song_corrections.py — undoing a whole-song correction
that came from a play which could not testify.

The worked example is the real one: Dopamine's slot on 2026-12-01, as his
store held it afterwards — the bad -5850 ms whole-song entry third in a slot
history whose current value two later, healthier locks had already replaced.
Everything here runs against a temp store; nothing reads or writes
/home/javi/SpotFX/storage.
"""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
SCRIPT = REPO / "scripts" / "repair_whole_song_corrections.py"

URI = "spotify:track:7vFKcXQ39f74XNrZmXADIT"
SETLIST = "b203c291-ae6f-47ea-a9ab-f8f91a229272"
AT = "2026-12-01T18:32:59.466035+00:00"


@pytest.fixture(scope="module")
def mod():
    spec = importlib.util.spec_from_file_location("repair_wsc", SCRIPT)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def _sidecar(history, *, current, root_extra=()):
    return {
        "spotify_uri": URI, "title": "Dopamine", "artist": "Wooli, Tape B",
        "npz_file": "Wooli, Tape B - Dopamine.npz", "duration_ms": 158896,
        "timestamp_offset_ms": -650, "offset_quality": 0.994,
        "perception_trim_ms": 0, "offset_verification": "auto_verified",
        "offset_history": [
            {"iso_timestamp": "2026-12-01T21:37:59.911854+00:00",
             "offset_ms": -2350, "quality": 0.812, "window_count": 6},
            {"iso_timestamp": AT, "offset_ms": -5850, "quality": 0.963,
             "source": "whole-song"},
            *root_extra,
        ],
        "setlist_offsets": {SETLIST: {
            "timestamp_offset_ms": current, "offset_quality": 0.812,
            "observed_cut_ms": 0, "history": list(history),
            "anti_corr_count": 0, "coarse_locked": True, "perception_trim_ms": 0}},
    }


HEALED = [  # his store as it stands now: two later locks over the bad entry
    {"offset_ms": -2392, "quality": 0.812, "source": "sweep-accum",
     "generated_at": "2026-12-01T21:37:59.919005+00:00"},
    {"offset_ms": -2350, "quality": 0.812, "source": "sweep-single",
     "generated_at": "2026-12-01T21:36:43.286310+00:00"},
    {"offset_ms": -5850, "quality": 0.963, "source": "whole-song",
     "generated_at": AT},
]
UNHEALED = [HEALED[2]]          # replace_history left exactly one entry


def _store(tmp_path, sidecar, *, locked=False, setlist_id=SETLIST):
    """`locked` is the play's own hard-lock flag; the check's log entry
    records the same flag (`play_locked`), so the two always agree."""
    storage = tmp_path / "storage"
    (storage / "audio_shapes").mkdir(parents=True)
    (storage / "audio_shapes" / "Wooli, Tape B - Dopamine.json").write_text(
        json.dumps(sidecar, indent=2), encoding="utf-8")
    # The librosa sidecar carries the same uri and must never be touched.
    (storage / "audio_shapes" / "Wooli, Tape B - Dopamine.librosa.json").write_text(
        json.dumps({"spotify_uri": URI, "librosa": True}), encoding="utf-8")
    (storage / "whole_song_checks.json").write_text(json.dumps([{
        "at": AT, "uri": URI, "title": "Dopamine", "artist": "Wooli, Tape B",
        "play_locked": locked, "action": "corrected",
        "reason": "-71 → -5850 ms: 18/19 windows at median r 0.96",
        "old_offset_ms": -71, "new_offset_ms": -5850, "vote_offset_ms": -5850,
        "wins": 18, "n_windows": 19, "median_r": 0.963, "median_r_saved": 0.004,
        "saved": True,
    }]), encoding="utf-8")
    (storage / "lock_history.json").write_text(json.dumps({"entries": [{
        "at": "2026-12-01T18:32:59.282821+00:00", "uri": URI, "title": "Dopamine",
        "artist": "Wooli, Tape B", "setlist_id": setlist_id, "play_type": "skip",
        "locked": locked, "offset_ms": -2125, "quality": 0.326, "n_windows": 9,
        "grade": "F",
    }]}), encoding="utf-8")
    return storage


def _run(storage, *args):
    out = subprocess.run([sys.executable, str(SCRIPT), "--storage", str(storage),
                          "--since", "all", *args],
                         cwd=REPO, capture_output=True, text=True, timeout=300)
    assert out.returncode == 0, out.stdout + out.stderr
    return out.stdout


def _slot(storage):
    data = json.loads((storage / "audio_shapes"
                       / "Wooli, Tape B - Dopamine.json").read_text())
    return data, data["setlist_offsets"][SETLIST]


# ── The dry run is a dry run ─────────────────────────────────────────────────

def test_the_default_run_writes_nothing_and_says_what_it_would_do(tmp_path):
    storage = _store(tmp_path, _sidecar(HEALED, current=-2392))
    before = (storage / "audio_shapes" / "Wooli, Tape B - Dopamine.json").read_text()
    out = _run(storage)
    assert "DRY RUN" in out and "blend_unverified" in out
    assert "drop 1 slot-history entry" in out
    assert "re-run with --apply" in out
    assert (storage / "audio_shapes"
            / "Wooli, Tape B - Dopamine.json").read_text() == before
    assert not (storage / "backups").exists()


# ── The repair his store actually needs ──────────────────────────────────────

def test_the_bad_entry_goes_and_the_healthier_later_locks_are_left_alone(tmp_path):
    """Dopamine's slot had been re-locked twice at about -2.35 s by 21:38Z.
    Those are his song's own measurements and post-date the damage, so only
    the poisoned history entry is removed."""
    storage = _store(tmp_path, _sidecar(HEALED, current=-2392))
    out = _run(storage, "--apply")
    assert "keep current -2392" in out
    data, slot = _slot(storage)
    assert [h["offset_ms"] for h in slot["history"]] == [-2392, -2350]
    assert slot["timestamp_offset_ms"] == -2392
    assert all(h.get("source") != "whole-song" for h in data["offset_history"])
    # The next play loads the MEDIAN of that history, which is what the bad
    # entry was poisoning: it now sits between his two real locks instead of
    # being dragged toward -5850.
    sys.path.insert(0, str(REPO))
    from services.auto_offset_service import _median_offset
    assert _median_offset(slot["history"]) == -2371
    assert _median_offset(HEALED) == -2392      # before: the bad entry voting


def test_a_slot_still_reading_the_bad_value_is_put_back_where_it_was(tmp_path):
    """The other branch: nothing healthy has landed since, so the slot still
    reads -5850 and `replace_history` left its history with only that. The
    pre-correction -71 ms the log recorded goes back, as the one entry."""
    storage = _store(tmp_path, _sidecar(UNHEALED, current=-5850))
    out = _run(storage, "--apply")
    assert "restore current -5850 -> -71" in out
    _data, slot = _slot(storage)
    assert slot["timestamp_offset_ms"] == -71
    assert [(h["offset_ms"], h["source"]) for h in slot["history"]] == [
        (-71, "restored-pre-whole-song")]


def test_it_is_idempotent_and_backs_up_before_it_writes(tmp_path):
    storage = _store(tmp_path, _sidecar(HEALED, current=-2392))
    _run(storage, "--apply")
    backups = sorted((storage / "backups").iterdir())
    assert len(backups) == 1 and "pre-whole-song-repair" in backups[0].name
    assert json.loads(backups[0].read_text())["setlist_offsets"][SETLIST][
        "history"][2]["offset_ms"] == -5850, "the backup holds the damage"
    after = (storage / "audio_shapes" / "Wooli, Tape B - Dopamine.json").read_text()
    out = _run(storage, "--apply")
    assert "already repaired" in out and "0 repaired" in out
    assert (storage / "audio_shapes"
            / "Wooli, Tape B - Dopamine.json").read_text() == after
    assert len(list((storage / "backups").iterdir())) == 1, "no backup for a no-op"


def test_only_the_field_it_names_is_rewritten(tmp_path):
    """Raw-dict edit: every other field, and the key order, survives — the
    sidecar is never re-serialised through AudioShapeMeta (AGENTS.md)."""
    storage = _store(tmp_path, _sidecar(HEALED, current=-2392))
    path = storage / "audio_shapes" / "Wooli, Tape B - Dopamine.json"
    before = json.loads(path.read_text())
    _run(storage, "--apply")
    after = json.loads(path.read_text())
    assert list(before) == list(after)
    for key in before:
        if key in ("offset_history", "setlist_offsets"):
            continue
        assert before[key] == after[key], key
    librosa = storage / "audio_shapes" / "Wooli, Tape B - Dopamine.librosa.json"
    assert json.loads(librosa.read_text()) == {"spotify_uri": URI, "librosa": True}


# ── What it refuses to decide ────────────────────────────────────────────────

def test_a_play_that_locked_keeps_its_correction(tmp_path):
    storage = _store(tmp_path, _sidecar(HEALED, current=-2392), locked=True)
    out = _run(storage, "--apply")
    assert "correction stands" in out and "0 repaired" in out
    _data, slot = _slot(storage)
    assert len(slot["history"]) == 3


def test_a_correction_outside_a_set_list_is_not_undone_on_a_window_count(tmp_path):
    """The guard's short_play gate needs the span the check now records. For
    an older entry the window count is only a LOWER BOUND on the capture (flat
    windows are skipped), so it is printed as a note and never acted on —
    judged on it alone this script would have undone Young Turks."""
    storage = _store(tmp_path, _sidecar(HEALED, current=-2392), setlist_id=None)
    out = _run(storage, "--apply")
    assert "correction stands" in out and "0 repaired" in out
    assert "MAY have been cut short" in out
    _data, slot = _slot(storage)
    assert len(slot["history"]) == 3


def test_a_recorded_span_or_skew_does_refuse_it(tmp_path):
    """Entries written from this change onwards carry the provenance, and
    then both of the other two gates can be re-decided honestly."""
    for extra, gate in (({"play_span_ms": 99_000, "song_duration_ms": 158_896},
                         "short_play"),
                        ({"clock_skew_ms": -5850,
                          "clock_source": "the player's own clock"},
                         "clock_untrusted")):
        storage = _store(tmp_path / gate, _sidecar(HEALED, current=-2392),
                         setlist_id=None)
        log = storage / "whole_song_checks.json"
        entries = json.loads(log.read_text())
        entries[0].update(extra)
        log.write_text(json.dumps(entries), encoding="utf-8")
        out = _run(storage, "--apply")
        assert gate in out and "1 repaired" in out, out


def test_a_check_with_no_play_on_record_is_left_alone(tmp_path):
    storage = _store(tmp_path, _sidecar(HEALED, current=-2392))
    (storage / "lock_history.json").write_text(json.dumps({"entries": []}),
                                               encoding="utf-8")
    out = _run(storage, "--apply")
    assert "no lock-history entry" in out and "0 repaired" in out


def test_a_missing_store_is_reported_not_crashed(tmp_path):
    out = subprocess.run([sys.executable, str(SCRIPT), "--storage",
                          str(tmp_path / "nope")],
                         cwd=REPO, capture_output=True, text=True, timeout=120)
    assert out.returncode == 1 and "nothing to do" in out.stdout
