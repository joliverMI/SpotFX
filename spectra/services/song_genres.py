"""A SONG'S GENRES, offline — what the detector's genre defaults read.

TWO SOURCES, the capture sidecar first. Every captured song's audio-shape
sidecar (`storage/audio_shapes/<stem>.json`) carries the `genres` SpotFX
wrote when it captured the song (1,304 of 1,311 sidecars on 2026-11-29);
his profile library (`storage/profiles/*.json`, `artist_genre`) carries
them for more songs still (1,815), including songs captured before the
sidecar held them. Together they cover 1,203 of the 1,207 songs in the drop
store. The sidecar is preferred because it is the song's own capture
record; the profile is the fallback and the wider net.

WHY NOT THE BRIDGE. spectra/services/bridge.py already reports the PLAYING
song's genres, but detection also runs read-through on a plain GET and in
bulk from scripts, where nothing is playing. Reading the stored metadata is
the one path that answers the same way in all three.

READ-ONLY, and plain dicts — never the SongProfile model (the S3
import-discipline rule), the same read-only scan song_library.py makes.
CACHED on the profiles directory's own mtime plus a time bound, so a bulk
walk over 1,200 songs parses the library once.
"""
from __future__ import annotations

import json
import logging
import threading
import time
from typing import Optional

from spectra import config
from spectra.services import analysis_reader

logger = logging.getLogger(__name__)

REBUILD_AFTER_S = 300.0

_lock = threading.Lock()
_profile_genres: Optional[dict[str, list[str]]] = None
_built_mono: float = 0.0
_built_sig: Optional[tuple] = None


def _signature() -> Optional[tuple]:
    try:
        st = config.PROFILES_DIR.stat()
    except OSError:
        return None
    return (str(config.PROFILES_DIR), st.st_mtime_ns)


def _build() -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    d = config.PROFILES_DIR
    if not d.exists():
        return out
    for path in d.glob("*.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:                                # noqa: BLE001
            continue
        if not isinstance(data, dict):
            continue
        uri = data.get("spotify_uri") or ""
        genres = data.get("artist_genre")
        if uri and isinstance(genres, list) and genres:
            out[uri] = [str(g) for g in genres if g]
    return out


def profile_genres() -> dict[str, list[str]]:
    """uri -> genres from the profile library, cached. Read-only."""
    global _profile_genres, _built_mono, _built_sig
    with _lock:
        sig = _signature()
        if (_profile_genres is None or sig != _built_sig
                or time.monotonic() - _built_mono > REBUILD_AFTER_S):
            _profile_genres = _build()
            _built_sig = sig
            _built_mono = time.monotonic()
        return _profile_genres


def genres_for(uri: str) -> list[str]:
    """One song's genres, lowercased, the sidecar's before the profile's.
    `[]` when neither source knows this song — "we can't tell", which every
    genre default must read as "no default applies", never as a match."""
    sidecar = analysis_reader.capture_sidecar(uri) or {}
    raw = sidecar.get("genres")
    if not (isinstance(raw, list) and raw):
        raw = profile_genres().get(uri) or []
    return [str(g).strip().lower() for g in raw if str(g).strip()]


def reset() -> None:
    """Tests."""
    global _profile_genres, _built_sig, _built_mono
    with _lock:
        _profile_genres = None
        _built_sig = None
        _built_mono = 0.0
