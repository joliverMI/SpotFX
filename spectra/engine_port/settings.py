"""Disco Lights' settings for the other engine: where it listens, whether
the mirror is on, and where the house program beside it answers.

One small file, config.ENGINE_LINK_FILE:

    {"address": "127.0.0.1:8739", "mirror": false, "house": "127.0.0.1:8738",
     "house_page": "https://example.lan:8738/"}

`house_page` is the house program's page as a browser reaches it, for the
House chip's tap and the Status page's link; without it a page opens the
`house` port on the host the browser used.

Every key is optional. `load()` is asked on every reach for the lights, so
it reads the file again only when the file has changed; a switch of the
mirror takes effect on the next write with no restart. A file that cannot
be read as these settings counts as no file, which leaves the mirror off,
and `problem` says why.
"""
from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass
from typing import Optional

import httpx

from spectra import config

logger = logging.getLogger(__name__)

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8739
#: The house program's own port (spectra/services/house_program.py).
DEFAULT_HOUSE_PORT = 8738


@dataclass(frozen=True)
class EngineLink:
    host: str = DEFAULT_HOST
    port: int = DEFAULT_PORT
    mirror: bool = False
    problem: Optional[str] = None
    house_host: str = DEFAULT_HOST
    house_port: int = DEFAULT_HOUSE_PORT
    #: Why the file's `house` could not be read, which leaves the default
    #: house address and every other setting as the file has it.
    house_problem: Optional[str] = None
    house_page: Optional[str] = None
    #: Why the file's `house_page` could not be read, which leaves a page
    #: opening the house port on the host the browser used.
    house_page_problem: Optional[str] = None

    @property
    def address(self) -> str:
        return f"{self.host}:{self.port}"

    @property
    def house_address(self) -> str:
        return f"{self.house_host}:{self.house_port}"


class BadSetting(ValueError):
    pass


def _address(value: object) -> tuple[str, int]:
    if not isinstance(value, str) or ":" not in value:
        raise BadSetting(f'address is "host:port", not {value!r}')
    host, _, port = value.rpartition(":")
    if not host or not port.isdigit() or not 0 < int(port) < 65536:
        raise BadSetting(f'address is "host:port", not {value!r}')
    return host, int(port)


def _house_address(value: object) -> tuple[str, int]:
    """_address, with the host as a web address takes it: an IPv6 host gets
    its brackets, and a host no request can be made to is refused."""
    host, port = _address(value)
    if ":" in host and not (host.startswith("[") and host.endswith("]")):
        host = f"[{host}]"
    try:
        httpx.URL(f"http://{host}:{port}")
    except httpx.InvalidURL as exc:
        raise BadSetting(f'address is "host:port", not {value!r} ({exc})') from None
    return host, port


def _parse(raw: object) -> EngineLink:
    if not isinstance(raw, dict):
        raise BadSetting("the file is not a JSON object")
    host, port = (_address(raw["address"]) if "address" in raw
                  else (DEFAULT_HOST, DEFAULT_PORT))
    mirror = raw.get("mirror", False)
    if not isinstance(mirror, bool):
        raise BadSetting(f"mirror is true or false, not {mirror!r}")
    house_host, house_port, house_problem = DEFAULT_HOST, DEFAULT_HOUSE_PORT, None
    if "house" in raw:
        try:
            house_host, house_port = _house_address(raw["house"])
        except BadSetting as exc:
            # A typo in the house address must not cost the engine's own
            # address and the mirror, which this file also holds.
            house_problem = f"house {exc}"
    house_page, house_page_problem = raw.get("house_page"), None
    if house_page is not None and not (isinstance(house_page, str)
                                       and house_page.startswith(("http://", "https://"))):
        house_page, house_page_problem = None, f"house_page is a web address, not {house_page!r}"
    return EngineLink(host, port, mirror, house_host=house_host, house_port=house_port,
                      house_problem=house_problem, house_page=house_page,
                      house_page_problem=house_page_problem)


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


def save(*, address: Optional[str] = None, mirror: Optional[bool] = None,
         house: Optional[str] = None) -> EngineLink:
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
    if house is not None:
        _house_address(house)
        raw["house"] = house
    _parse(raw)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(raw, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)
    return load()
