"""HOUSE SEASONS' library (spectra/models/season.py says why one file).

The same shape as spectra/services/house_store.py's library half: atomic
tmp+replace writes, read fresh on every call because it is small and only
ever changes on his edit, and a file that does not validate loads as EMPTY
rather than raising — a broken library must leave the house resting on his
own modes, never stop the layer.

NAMES ARE UNIQUE ignoring case, for the same reason a mode's is: he, Sonic
and Home Assistant all name a season by a word, and one word must mean one
season.

WHICH SEASON IS ON is NOT here. It lives in house_state.json with the rest
of the house's runtime record (spectra/models/house_mode.py's HouseState),
so a restart keeps it and there is no third file to keep in step.
"""
from __future__ import annotations

import json
import logging
import os
import tempfile
import threading
from typing import Optional

from spectra import config
from spectra.models.season import Season, SeasonLibrary, now_ms

logger = logging.getLogger(__name__)

_lock = threading.RLock()


class SeasonConflict(ValueError):
    """A name already belongs to another season."""


def _write_json(path, data: dict) -> None:
    path = str(path)
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path) or ".",
                               prefix=".seasons", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def load_library() -> SeasonLibrary:
    """His seasons. An absent or unreadable file is an EMPTY library, which
    reads as "no seasons" and leaves every mode exactly as he authored it."""
    path = config.SEASONS_FILE
    try:
        if not os.path.exists(path):
            return SeasonLibrary()
        with open(path, "r", encoding="utf-8") as fh:
            raw = json.load(fh)
    except Exception:                                    # noqa: BLE001
        logger.exception("seasons: unreadable library %s", path)
        return SeasonLibrary()
    if not raw:
        return SeasonLibrary()
    try:
        return SeasonLibrary(**raw)
    except Exception:                                    # noqa: BLE001
        logger.exception("seasons: library did not validate")
        return SeasonLibrary()


def save_library(lib: SeasonLibrary) -> None:
    _write_json(config.SEASONS_FILE, lib.model_dump())


def list_seasons() -> list[Season]:
    return list(load_library().seasons)


def get_season(season_id: Optional[str]) -> Optional[Season]:
    if not season_id:
        return None
    return next((s for s in load_library().seasons if s.id == season_id), None)


def find_season(name_or_id: str) -> Optional[Season]:
    """By id, then by exact name ignoring case — house_store.find_mode's
    own rule, so a season and a mode resolve the same way."""
    seasons = load_library().seasons
    hit = next((s for s in seasons if s.id == name_or_id), None)
    if hit is not None:
        return hit
    low = (name_or_id or "").strip().lower()
    return next((s for s in seasons if s.name.strip().lower() == low), None)


def put_season(new: Season) -> Season:
    """Create or replace one season. A name clash is REFUSED, never
    overwritten (the Light Show console's own rule, carried through
    house_store.put_mode)."""
    with _lock:
        lib = load_library()
        low = new.name.strip().lower()
        for s in lib.seasons:
            if s.id == new.id:
                continue
            if s.name.strip().lower() == low:
                raise SeasonConflict(f"a season called {s.name!r} already exists")
        at = next((i for i, s in enumerate(lib.seasons) if s.id == new.id), None)
        new = new.model_copy(update={"updated_ms": now_ms()})
        if at is None:
            lib.seasons.append(new)
        else:
            new = new.model_copy(update={"created_ms": lib.seasons[at].created_ms})
            lib.seasons[at] = new
        save_library(lib)
        return new


def delete_season(season_id: str) -> bool:
    with _lock:
        lib = load_library()
        kept = [s for s in lib.seasons if s.id != season_id]
        if len(kept) == len(lib.seasons):
            return False
        lib.seasons = kept
        save_library(lib)
        return True


def set_auto_enabled(on: bool) -> bool:
    """THE DATE CLOCK's master switch (the Admiral: "On by default.
    Toggleable in settings."). Returns the value now stored."""
    with _lock:
        lib = load_library()
        lib.auto_enabled = bool(on)
        save_library(lib)
        return lib.auto_enabled


def auto_enabled() -> bool:
    """Never raises: an unreadable library reads as the model default, and
    an empty library has no seasons to select anyway."""
    try:
        return bool(load_library().auto_enabled)
    except Exception:                                    # noqa: BLE001
        logger.exception("seasons: library unreadable — reading the clock as on")
        return True
