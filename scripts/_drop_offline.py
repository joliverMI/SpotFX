"""ISOLATION for the offline drop-training scripts — read his storage, write
nothing to it.

Three scripts work over his whole drop library offline: the training harness
(check_drop_training.py), the learned-ranker experiment
(experiment_drop_ranker.py) and the apply script (apply_retuned_drops.py).
All three need the same thing — the songs' stored audio shapes, beats and
genres, and the drop store, with every SPECTRA path repointed at a
throwaway copy so no run can touch his live data by accident. This module
is that one copy, so the three can never isolate differently.

THE SHAPE is scripts/check_transition_alignment.py's and the retired
check_drop_detector.py's: copy what the run reads into a temp directory,
rebind `spectra.config`'s module-level paths at it, and delete the
directory afterwards. The apply script is the ONE caller that writes a
store — it writes the COPY, diffs it, and only merges back into his own
file under its own `--apply` flag, never through this module.

Private (leading underscore) because it is not a command: `python
scripts/_drop_offline.py` does nothing.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Iterable, Optional

SPECTRA_STORE_FILES = ("drop_sequences.json", "room_controls.json")


def stem_index(live_root: Path) -> dict[str, str]:
    """{uri: audio-shape stem} from the capture sidecars — the same
    `spotify_uri` key analysis_reader._build_index reads, built here
    against the LIVE tree because the copy does not exist yet."""
    out: dict[str, str] = {}
    shapes = live_root / "storage" / "audio_shapes"
    if not shapes.exists():
        return out
    for path in shapes.glob("*.json"):
        if path.name.endswith((".librosa.json", ".lyrics.json")):
            continue
        try:
            uri = json.loads(path.read_text(encoding="utf-8")).get("spotify_uri") or ""
        except Exception:                                # noqa: BLE001
            continue
        if uri:
            out[uri] = path.stem
    return out


def read_store(live_root: Path) -> dict:
    """His drop store, parsed, from the LIVE tree. Read-only."""
    path = live_root / "storage" / "spectra" / "drop_sequences.json"
    if not path.exists():
        raise SystemExit(f"no drop store at {path}")
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise SystemExit(f"{path} is not a dict of songs")
    return raw


def store_path(live_root: Path) -> Path:
    return live_root / "storage" / "spectra" / "drop_sequences.json"


def isolate(live_root: Path, tmp: Path, uris: Iterable[str], *,
            index: Optional[dict[str, str]] = None,
            triggers: bool = False) -> dict[str, str]:
    """Copy exactly what these songs need into `tmp`, repoint every SPECTRA
    path at it, and return {uri: stem} for the songs that have BOTH an
    audio shape and a beat analysis — the two files the detector reads, so
    a song missing either is one no tuning can be scored on.

    The whole profile library comes along: song_genres.py reads
    `artist_genre` from it for the genre "no charge" default, and it is the
    fallback for songs whose capture sidecar predates sidecars carrying
    genres.

    `triggers=True` also copies THESE SONGS' triggers out of his
    triggers.json (every other song's left behind) — what a run that plays
    a show needs, and what a run that only scores the detector must not
    have: the detector reads no triggers at all."""
    from spectra import config as scfg
    idx = index if index is not None else stem_index(live_root)
    audio = tmp / "audio_shapes"
    audio.mkdir(parents=True, exist_ok=True)
    profiles = tmp / "profiles"
    profiles.mkdir(exist_ok=True)
    (tmp / "spectra").mkdir(exist_ok=True)
    live_shapes = live_root / "storage" / "audio_shapes"
    have: dict[str, str] = {}
    for uri in uris:
        stem = idx.get(uri)
        if stem is None:
            continue
        if not ((live_shapes / f"{stem}.npz").exists()
                and (live_shapes / f"{stem}.librosa.json").exists()):
            continue
        for suffix in (".json", ".librosa.json", ".npz"):
            src = live_shapes / f"{stem}{suffix}"
            if src.exists():
                shutil.copyfile(src, audio / f"{stem}{suffix}")
        have[uri] = stem
    live_profiles = live_root / "storage" / "profiles"
    if live_profiles.exists():
        for path in live_profiles.glob("*.json"):
            shutil.copyfile(path, profiles / path.name)
    for name in SPECTRA_STORE_FILES:
        src = live_root / "storage" / "spectra" / name
        if src.exists():
            shutil.copyfile(src, tmp / "spectra" / name)
    if triggers:
        live_triggers = live_root / "storage" / "spectra" / "triggers.json"
        all_triggers = {}
        if live_triggers.exists():
            try:
                all_triggers = json.loads(live_triggers.read_text(encoding="utf-8"))
            except Exception:                            # noqa: BLE001
                all_triggers = {}
        picked = {u: all_triggers.get(u, []) for u in have}
        (tmp / "spectra" / "triggers.json").write_text(
            json.dumps(picked), encoding="utf-8")
    scfg.AUDIO_SHAPES_DIR = audio
    scfg.PROFILES_DIR = profiles
    scfg.DROP_SEQUENCES_FILE = tmp / "spectra" / "drop_sequences.json"
    scfg.DROP_EDIT_LOG_FILE = tmp / "spectra" / "drop_edit_log.json"
    scfg.ROOM_CONTROLS_FILE = tmp / "spectra" / "room_controls.json"
    scfg.TRIGGERS_FILE = tmp / "spectra" / "triggers.json"
    scfg.FIRE_HISTORY_FILE = tmp / "spectra" / "fire_history.json"
    scfg.SHOW_LOG_FILE = tmp / "spectra" / "show_log.json"
    scfg.SETTINGS_LOG_FILE = tmp / "spectra" / "settings_log.json"
    return have


def hold_every_analysis(songs: int) -> None:
    """Score every tuning on the SAME analysis per song: the live memo is
    bounded to 8 songs, right for a room playing one song at a time and
    wrong for a walk over hundreds."""
    from spectra.services import drop_detector
    drop_detector.MEMO_SONGS = max(drop_detector.MEMO_SONGS, int(songs) + 8)


def room_thresholds(confident=None, suggested=None, floor=None) -> tuple[float, float, float]:
    """(confident, suggested, energy floor) — HIS ROOM's own settings from
    the isolated copy unless a caller names one. A retune does not get to
    move his settings, so every offline run is scored in the world he is
    actually in."""
    from spectra.services import room_controls
    c = room_controls.load_room_controls()
    return (float(c.drop_confident_score) if confident is None else float(confident),
            float(c.drop_suggested_score) if suggested is None else float(suggested),
            float(c.drop_floor) if floor is None else float(floor))
