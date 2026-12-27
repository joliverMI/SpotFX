"""The Live view's House plan: the house map's export, plus what he changed
on that view and the map does not hold yet.

The MAP (config.HOUSE_PLAN_MAP_FILE) is the house-map tool's `export` file
and is never edited here. The CHANGES (config.HOUSE_PLAN_CHANGES_FILE) are
his: each is one light's whole wanted place, keyed by the light's
`spectra_id`, so it needs no replay and survives a newer export.

A change is WAITING until the export agrees with it. Only installing a new
export that agrees drops it, so a later move made on the map is not overridden
by an old one made here. A press or an undo never drops one: the map may
already hold a move whose export is not here yet, and a light put back in the
meantime has to wait again when that export arrives. A turn is the exception:
the export carries no facing, so a turned light's change is kept (but not
counted as waiting). READING NEVER WRITES: the crew may read while it may
change nothing (ops/spectra_service `house_plan_read`).

`install_map` is the one way a new export gets in.

NOTHING THAT DRIVES A LIGHT READS EITHER FILE. A plan position is not a
measurement: it never reaches a footprint, a camera pose, an anchor or an
effect.
"""
from __future__ import annotations

import contextlib
import fcntl
import json
import logging
import math
import os
import shutil
import tempfile
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal, Optional

from pydantic import BaseModel, Field, FiniteFloat, model_validator

from spectra import config

logger = logging.getLogger(__name__)

EXPORT_FORMAT = 1
UNDO_DEPTH = 40
MAX_CHANGES = 500
MAX_RUN_POINTS = 64
MAX_ID_LENGTH = 200
#: inches: closer than this, the map holds the spot he chose
SAME_SPOT_IN = 0.5

_lock = threading.Lock()


@contextlib.contextmanager
def _writing():
    """One writer at a time, across processes: the install script writes these
    files from outside the running app."""
    config.HOUSE_PLAN_CHANGES_FILE.parent.mkdir(parents=True, exist_ok=True)
    with _lock, open(f"{config.HOUSE_PLAN_CHANGES_FILE}.lock", "a") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        yield


class HousePlanError(Exception):
    """A stored file cannot be read. Nothing is written over it."""


Point = tuple[FiniteFloat, FiniteFloat]


class Spot(BaseModel):
    """Where one light is wanted. `on_plan` False = taken off the plan."""

    on_plan: bool = True
    position: Optional[Point] = None
    run: Optional[list[Point]] = Field(default=None, min_length=2, max_length=MAX_RUN_POINTS)
    height_band: Literal["low", "middle", "high"] = "middle"
    level: str = Field(default="main", max_length=40)
    turn: FiniteFloat = Field(default=0, ge=0, lt=360)

    @model_validator(mode="after")
    def _one_place(self):
        if self.on_plan and (self.position is None) == (self.run is None):
            raise ValueError("a light on the plan has a position or a run, not both")
        return self


class _Stored(Spot):
    @model_validator(mode="before")
    @classmethod
    def _whole(cls, value):
        # A press writes every field; a default filled in here would hide one
        # the file has lost, and the code reading the raw entry would fail.
        if not isinstance(value, dict) or not value.keys() >= Spot.model_fields.keys():
            raise ValueError("a saved spot lacks a field")
        return value


class _Store(BaseModel):
    changes: dict[str, _Stored]
    undo: list[dict[str, _Stored]]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class _Shape(BaseModel):
    id: str
    name: str
    level: str
    outline: list[Point] = Field(min_length=3)


class _Opening(BaseModel):
    level: str
    line: list[Point] = Field(min_length=2, max_length=2)


class _Light(BaseModel):
    spectra_id: Optional[str]
    name: str
    level: str
    placed: bool
    position: Optional[Point] = None
    run: Optional[list[Point]] = Field(default=None, min_length=2)
    height_band: Optional[Literal["low", "middle", "high"]] = None
    #: no default: an export that lost it would turn every guess into a real spot
    sure: Optional[Literal["measured", "confirmed", "approximate", "guess", "unknown"]]

    @model_validator(mode="after")
    def _placed_somewhere(self):
        if self.placed and self.position is None and self.run is None:
            raise ValueError("a placed light has a position or a run")
        if self.placed and self.sure is None:
            raise ValueError("a placed light says how sure its spot is")
        return self


class _Export(BaseModel):
    """What the view relies on. It only checks: the file itself is served and
    kept as written, with every field this does not name."""

    format: Literal[1]
    map_version: str
    rooms: list[_Shape]
    lights: list[_Light]
    furniture: list[_Shape] = []
    openings: list[_Opening] = []


def _checked(raw: bytes) -> dict:
    try:
        data = json.loads(raw)
        _Export.model_validate(data)
    except ValueError as exc:
        raise HousePlanError(f"not a format {EXPORT_FORMAT} house map export: {exc}") from exc
    return data


def load_map() -> Optional[dict]:
    """The export, or None when none has been put there yet."""
    try:
        raw = config.HOUSE_PLAN_MAP_FILE.read_bytes()
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise HousePlanError(f"the house map file cannot be read: {exc}") from exc
    return _checked(raw)


def _load_store() -> dict:
    path = config.HOUSE_PLAN_CHANGES_FILE
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except FileNotFoundError:
        return {"format": 1, "changes": {}, "undo": []}
    except (OSError, ValueError) as exc:
        raise HousePlanError(f"the saved plan changes cannot be read: {exc}") from exc
    try:
        _Store.model_validate(data)
    except ValueError as exc:
        raise HousePlanError(f"the saved plan changes cannot be read: {exc}") from exc
    return data


def _replace(path, content: bytes) -> None:
    """Write whole or not at all, keeping the previous version as `.bak`."""
    folder = os.path.dirname(str(path)) or "."
    os.makedirs(folder, exist_ok=True)
    if os.path.exists(path):
        shutil.copy2(path, f"{path}.bak")
    fd, tmp = tempfile.mkstemp(dir=folder, prefix="house_plan", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _save_store(store: dict) -> None:
    _replace(config.HOUSE_PLAN_CHANGES_FILE, json.dumps(store, indent=2).encode("utf-8"))


def _map_lights(data: Optional[dict]) -> dict[str, dict]:
    return {light["spectra_id"]: light for light in (data or {}).get("lights", [])
            if light.get("spectra_id")}


def _map_spot(light: Optional[dict]) -> dict:
    """The map's own place for a light, in a change's shape."""
    if not light or not light.get("placed"):
        return Spot(on_plan=False).model_dump(mode="json")
    run = light.get("run")
    return Spot(position=None if run else light.get("position"), run=run,
                height_band=light.get("height_band") or "middle",
                level=light.get("level") or "main").model_dump(mode="json")


def _close(a, b) -> bool:
    return math.dist(a, b) <= SAME_SPOT_IN


def reached(change: dict, light: Optional[dict]) -> bool:
    """True once the map holds what this change asks for."""
    if not change["on_plan"]:
        return not (light and light.get("placed"))
    # A guess on the map is only a suggestion: accepting it moves nothing,
    # and is still news to the map until the map stops calling it a guess.
    if not light or not light.get("placed") or light.get("sure") == "guess":
        return False
    if (light.get("height_band") or "middle") != change["height_band"]:
        return False
    if (light.get("level") or "main") != change["level"]:
        return False
    run = light.get("run")
    if change["run"]:
        return bool(run) and len(run) == len(change["run"]) and all(
            _close(a, b) for a, b in zip(run, change["run"]))
    return not run and _close(light["position"], change["position"])


def _drop_reached(data: dict, store: dict) -> bool:
    lights = _map_lights(data)
    # Installing the same export again says nothing new about the map, so it
    # must not drop a light put back since.
    done = [key for key, change in store["changes"].items()
            if change.get("map_version") != data["map_version"]
            and not change["turn"] and reached(change, lights.get(key))]
    for key in done:
        del store["changes"][key]
    return bool(done)


def _view(data: Optional[dict], store: dict, map_error: Optional[str] = None) -> dict:
    lights = _map_lights(data)
    changes = {
        key: {**change, "waiting": data is None or not reached(change, lights.get(key))}
        for key, change in store["changes"].items()
    }
    return {"map": data, "map_error": map_error, "changes": changes,
            "can_undo": bool(store["undo"])}


def current_view() -> dict:
    """Writes nothing. An unreadable map still serves the changes."""
    with _lock:
        try:
            data, error = load_map(), None
        except HousePlanError as exc:
            logger.warning("house plan: %s", exc)
            data, error = None, str(exc)
        return _view(data, _load_store(), error)


def problem() -> Optional[str]:
    """Why the plan cannot be shown or saved, for the status page."""
    try:
        load_map()
        _load_store()
    except HousePlanError as exc:
        return str(exc)
    return None


def put_changes(patch: dict[str, Spot]) -> dict:
    """One press: every light in `patch` moves together and undoes together."""
    with _writing():
        data = load_map()
        store = _load_store()
        lights = _map_lights(data)
        before = {}
        for key, spot in patch.items():
            shown = store["changes"].get(key)
            before[key] = ({k: shown[k] for k in Spot.model_fields} if shown
                           else _map_spot(lights.get(key)))
            store["changes"][key] = {
                **spot.model_dump(mode="json"), "at": _now(),
                "map_version": (data or {}).get("map_version"),
            }
        store["undo"] = (store["undo"] + [before])[-UNDO_DEPTH:]
        if len(store["changes"]) > MAX_CHANGES:
            raise ValueError(f"the plan holds at most {MAX_CHANGES} changes")
        _save_store(store)
        return _view(data, store)


def undo() -> dict:
    """Put the lights of the newest press back where they were shown before it."""
    with _writing():
        data = load_map()
        store = _load_store()
        if not store["undo"]:
            raise ValueError("there is nothing to undo")
        for key, spot in store["undo"].pop().items():
            store["changes"][key] = {
                **spot, "at": _now(), "map_version": (data or {}).get("map_version")}
        _save_store(store)
        return _view(data, store)


def install_map(source: Path) -> str:
    """Check a new export and put it in place, byte for byte; returns its
    map_version. Changes it already holds are dropped, here and nowhere else."""
    raw = Path(source).read_bytes()
    data = _checked(raw)
    with _writing():
        _replace(config.HOUSE_PLAN_MAP_FILE, raw)
        store = _load_store()
        if _drop_reached(data, store):
            _save_store(store)
    return data["map_version"]
