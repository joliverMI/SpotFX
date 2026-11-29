"""scripts/dedupe_overlapping_drops.py (2026-11-29, the Admiral's
overlapping/duplicated drop sequences): the dry run lists every override a
re-detection moved past two beats and writes nothing; --apply backs the
store up and re-keys exactly those, his edit travelling byte for byte; a
dismissal and a genuinely lost drop are never re-keyed; a second run finds
nothing."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
URI = "spotify:track:dedupe1"
OTHER = "spotify:track:dedupe2"
BEAT = 500.0


def _script():
    spec = importlib.util.spec_from_file_location(
        "dedupe_overlapping_drops", REPO / "scripts" / "dedupe_overlapping_drops.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _det(drop, lull, charge):
    return {"key": f"drop:{drop}", "drop_ms": drop, "lull_ms": lull, "charge_ms": charge,
            "score": 1.2, "tier": "confident", "notes": []}


def _ov(drop, lull, charge, **extra):
    return {"detected": {"drop_ms": drop, "lull_ms": lull, "charge_ms": charge,
                         "score": 1.2, "tier": "confident"},
            "state": "confirmed", "at": 1, **extra}


def _entry(dets, overrides):
    return {"detected": {"uri": URI, "beat_ms": BEAT, "stamp": "t", "excluded": [],
                         "detector_version": "t", "tempo_bpm": 120.0,
                         "sequences": dets},
            "overrides": overrides}


@pytest.fixture
def store(tmp_path):
    """A whole-song shift of +1400 ms (2.8 beats): three drops of his, each
    re-found past the two-beat reach. Plus a dismissal he made and a drop
    the analysis really lost — neither is this script's business."""
    path = tmp_path / "drop_sequences.json"
    dets = [_det(21_400, 17_400, 12_400), _det(51_400, 47_400, 42_400),
            _det(81_400, 77_400, 72_400)]
    overrides = {
        "drop:20000": _ov(20_000, 16_000, 11_000),
        "drop:50000": _ov(50_000, 46_000, 41_000, lull_ms=46_500),
        "drop:80000": _ov(80_000, 76_000, 71_000),
        "drop:120000": _ov(120_000, 116_000, 111_000, state="dismissed"),
        "drop:160000": _ov(160_000, 156_000, 151_000),      # really lost
    }
    data = {URI: _entry(dets, overrides),
            OTHER: _entry([_det(30_000, 26_000, 21_000)],
                          {"drop:30100": _ov(30_000, 26_000, 21_000)})}
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def _report(path, *args, capsys=None):
    mod = _script()
    import sys
    argv = sys.argv
    sys.argv = ["dedupe", "--file", str(path), "--json", *args]
    try:
        assert mod.main() == 0
    finally:
        sys.argv = argv
    return json.loads(capsys.readouterr().out)


def test_the_dry_run_lists_the_moved_overrides_and_writes_nothing(store, capsys):
    before = store.read_text(encoding="utf-8")
    rep = _report(store, capsys=capsys)
    assert rep["counts"]["rekey"] == 3
    assert rep["counts"]["doubled"] == 0          # the code fix removes the double row
    song = next(s for s in rep["songs"] if s["uri"] == URI)
    assert [(r["key"], r["to_key"], r["shift_ms"]) for r in song["rekey"]] == [
        ("drop:20000", "drop:21400", 1400),
        ("drop:50000", "drop:51400", 1400),
        ("drop:80000", "drop:81400", 1400)]
    # the dismissal and the genuinely lost drop are orphans, not re-keys
    assert {o["key"] for o in song["orphans"]} == {"drop:120000", "drop:160000"}
    # the other song pairs within two beats already: nothing to do
    assert all(s["uri"] != OTHER for s in rep["songs"])
    assert store.read_text(encoding="utf-8") == before


def test_apply_backs_up_and_rekeys_his_edit_byte_for_byte(store, capsys):
    was = json.loads(store.read_text(encoding="utf-8"))[URI]["overrides"]
    _report(store, "--apply", capsys=capsys)
    backups = list(store.parent.glob("drop_sequences.json.bak-dedupe-*"))
    assert len(backups) == 1
    assert json.loads(backups[0].read_text(encoding="utf-8"))[URI]["overrides"] == was

    now = json.loads(store.read_text(encoding="utf-8"))[URI]["overrides"]
    assert set(now) == {"drop:21400", "drop:51400", "drop:81400",
                        "drop:120000", "drop:160000"}
    moved = now["drop:51400"]
    assert moved["rekeyed_from"] == "drop:50000"
    assert {k: v for k, v in moved.items() if k != "rekeyed_from"} == was["drop:50000"]
    assert moved["lull_ms"] == 46_500                 # his dragged lull, untouched
    assert now["drop:120000"] == was["drop:120000"]   # the dismissal never travels
    assert now["drop:160000"] == was["drop:160000"]

    rep = _report(store, capsys=capsys)              # a second run finds nothing to do
    assert rep["counts"]["rekey"] == 0


def test_after_the_rekey_the_view_still_shows_one_sequence_per_drop(store, capsys,
                                                                   monkeypatch):
    from spectra import config as scfg
    from spectra.services import drop_sequences as ds
    monkeypatch.setattr(scfg, "DROP_SEQUENCES_FILE", store)
    monkeypatch.setattr(scfg, "TRIGGERS_FILE", store.parent / "triggers.json")
    v = ds.view(URI, triggers=[])
    keyed = [(s["key"], s["drop_ms"], s["state"], s["detection_lost"])
             for s in v["sequences"]]
    assert len(keyed) == 5, keyed                     # 3 his moved + dismissal + lost
    assert sum(1 for s in v["sequences"] if s["detection_lost"]) == 2

    _report(store, "--apply", capsys=capsys)
    v2 = ds.view(URI, triggers=[])
    assert len(v2["sequences"]) == 5
    assert [s["drop_ms"] for s in v2["sequences"] if not s["detection_lost"]] == [
        21_400, 51_400, 81_400]
    assert sum(1 for s in v2["sequences"] if s["detection_lost"]) == 2
