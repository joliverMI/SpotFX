"""Disco Lights' settings for the other engine: where it listens and
whether the mirror is on.

One small file, config.ENGINE_LINK_FILE:

    {"address": "127.0.0.1:8739", "mirror": false}

Both keys are optional. `load()` is asked on every reach for the lights, so
it reads the file again only when the file has changed; a switch of the
mirror takes effect on the next write with no restart. A file that cannot
be read as these two settings counts as no file, which leaves the mirror
off, and `problem` says why.
"""
from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass
from typing import Optional

from spectra import config

logger = logging.getLogger(__name__)

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8739


@dataclass(frozen=True)
class EngineLink:
    host: str = DEFAULT_HOST
    port: int = DEFAULT_PORT
    mirror: bool = False
    problem: Optional[str] = None

    @property
    def address(self) -> str:
        return f"{self.host}:{self.port}"


class BadSetting(ValueError):
    pass


def _address(value: object) -> tuple[str, int]:
    if not isinstance(value, str) or ":" not in value:
        raise BadSetting(f'address is "host:port", not {value!r}')
    host, _, port = value.rpartition(":")
    if not host or not port.isdigit() or not 0 < int(port) < 65536:
        raise BadSetting(f'address is "host:port", not {value!r}')
    return host, int(port)


def _parse(raw: object) -> EngineLink:
    if not isinstance(raw, dict):
        raise BadSetting("the file is not a JSON object")
    host, port = (_address(raw["address"]) if "address" in raw
                  else (DEFAULT_HOST, DEFAULT_PORT))
    mirror = raw.get("mirror", False)
    if not isinstance(mirror, bool):
        raise BadSetting(f"mirror is true or false, not {mirror!r}")
    return EngineLink(host, port, mirror)


_seen: object = None
_loaded = EngineLink()


def load() -> EngineLink:
    global _seen, _loaded
    path = config.ENGINE_LINK_FILE
    try:
        stat = os.stat(path)
        seen = (str(path), stat.st_ino, stat.st_mtime_ns, stat.st_ctime_ns,
                stat.st_size)
    except OSError:
        seen = (str(path), None)
    if seen == _seen:
        return _loaded
    _seen = seen
    if seen[1] is None:
        _loaded = EngineLink()
        return _loaded
    try:
        _loaded = _parse(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError) as exc:
        _loaded = EngineLink(problem=str(exc))
        logger.warning("engine link settings unreadable, so the default "
                       "address and the mirror off: %s", exc)
    return _loaded


def save(*, address: Optional[str] = None, mirror: Optional[bool] = None) -> EngineLink:
    """Change the settings named and keep every other key in the file."""
    path = config.ENGINE_LINK_FILE
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raw = {}
    if not isinstance(raw, dict):
        raise BadSetting("the file is not a JSON object")
    if address is not None:
        _address(address)
        raw["address"] = address
    if mirror is not None:
        raw["mirror"] = bool(mirror)
    _parse(raw)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(raw, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)
    return load()
