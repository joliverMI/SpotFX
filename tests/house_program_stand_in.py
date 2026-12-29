"""Stand-ins for the house program that runs beside the other engine. Both
answer under the house program's own paths and shapes, reach no light, and
listen only on a loopback port the system picks; SERVING holds those, the
only addresses a test may reach the house program at (tests/conftest.py).

`HouseStandIn`, for the mode follower in spectra/services/house_program.py,
answers the one question it asks, GET /api/house/mode, with a status in the
house program's own shape, written from a HouseMode as the house program
would show that mode (`status_of`), and it can be stopped, started again
and slowed. `fetch` is that stand-in without a socket, for a test whose
clock is stepped; `serve()` listens on the event loop.

`HouseProgramStandIn`, for the pages' and Sonic's requests, answers every
path that module's docstring lists, records each request, and keeps the
modes, seasons and switch it is told, as the program does:

  * paths under /api/house/; a write must be sent as application/json or it
    is refused 415
  * POST settings changes `enabled` and nothing else: any other key is a 422
  * POST modes and seasons change only the fields sent, under the record's
    id (flow and transitions one value at a time); with no id they create
    one; a record that does not pass Disco Lights' own model is a 422 with
    `problems`; an unknown id is a 404
  * POST mode answers 404 for a mode it does not know; every pick answers
    with the status as it then stands
  * `unreachable` makes every answer the 503 the program gives when its
    engine does not answer

Its `requests` holds every request read, in order. It serves from a thread,
so a test may ask it from asyncio.run.
"""
from __future__ import annotations

import asyncio
import copy
import dataclasses
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Optional

from pydantic import ValidationError

from spectra.models.house_mode import HouseMode

HOST = "127.0.0.1"
PREFIX = "/api/house/"

#: (host, port) of every stand-in listening now: the only addresses a test
#: may reach the house program at (tests/conftest.py).
SERVING: set[tuple[str, int]] = set()


def status_of(mode: Optional[HouseMode], *, levels: Optional[dict] = None,
              enabled: bool = True, media_lighting: bool = True,
              holder: Optional[str] = None, asleep: bool = False) -> dict:
    """The house program's status while `mode` is its mode. `levels` is
    {light: music_level / 100}, the lights each music level reaches. With
    no mode it has no music, colour or scene part at all, as the installed
    house program answers before its first switch."""
    out = {
        "mode": None if mode is None else {"id": mode.id, "name": mode.name},
        "enabled": enabled, "source": "spectra", "since_ms": 1_800_000_000_000,
        "manual": True, "ha_value": None, "ha_value_ms": None, "ha_mapped_mode": None,
        "clock_mode": None, "active": mode is not None and enabled,
        "phase": "resting" if mode is not None and enabled else "inactive",
        "reason": "", "problems": [], "recent": [], "holds_lights": True,
        "base_holder": holder, "look_waiting": None, "asleep": asleep,
        "media": {"source": None, "state": None, "since_ms": None, "active": False,
                  "mode": None, "words": []},
        "tv_music": None, "tv_power": None,
        "media_lighting": {"on": media_lighting, "reported": True, "since_ms": None,
                           "source": "ha"},
        "season": {"season": None, "manual": False, "auto_enabled": True,
                   "clock_season": None, "count": 0},
        "seam_active": mode is not None and enabled,
        "seam_reason": None, "tv_strip": None,
    }
    if mode is not None:
        out["music"] = {"playing": holder == "music",
                        "policy": mode.music if media_lighting else "ignore",
                        "hue": mode.music_hue if media_lighting else "hold",
                        "mode_policy": mode.music, "mode_hue": mode.music_hue,
                        "debounce_s": mode.transitions.music_debounce_s,
                        "levels": dict(levels or {})}
        out["colour"] = {"change": mode.flow.colour_change,
                         "drift_deg_per_min": mode.flow.journey_deg_per_min,
                         "reroll_every_min": mode.flow.reroll_every_min,
                         "paused_because": None, "wheel_position_deg": 0.0, "set": None}
    return out


class HouseStandIn:
    def __init__(self, status: dict) -> None:
        self.status = status
        self.stopped = False
        #: Seconds each answer takes; more than the reader waits is a
        #: house program that answers too late.
        self.delay_s = 0.0
        self.asked = 0
        self._server: Optional[asyncio.base_events.Server] = None
        self.port: Optional[int] = None

    async def fetch(self, host: str, port: int) -> object:
        self.asked += 1
        if self.stopped:
            raise ConnectionRefusedError(f"nothing listens on {host}:{port}")
        answer = copy.deepcopy(self.status)
        if self.delay_s:
            await asyncio.sleep(self.delay_s)
        return answer

    async def serve(self) -> "HouseStandIn":
        self._server = await asyncio.start_server(self._serve, HOST, 0)
        self.port = self._server.sockets[0].getsockname()[1]
        SERVING.add((HOST, self.port))
        return self

    async def close(self) -> None:
        SERVING.discard((HOST, self.port))
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None

    async def _serve(self, reader: asyncio.StreamReader,
                     writer: asyncio.StreamWriter) -> None:
        try:
            request = (await reader.readline()).decode("latin-1").split()
            while (await reader.readline()) not in (b"\r\n", b"\n", b""):
                pass
            self.asked += 1
            if request[:2] == ["GET", "/api/house/mode"]:
                status, body = "200 OK", json.dumps(self.status).encode()
            else:
                status, body = "404 Not Found", b'{"error": "no such path"}'
            writer.write(f"HTTP/1.1 {status}\r\nContent-Type: application/json\r\n"
                         f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n"
                         .encode() + body)
            await writer.drain()
        finally:
            writer.close()


@dataclasses.dataclass(frozen=True)
class Request:
    method: str
    path: str
    content_type: str
    body: Optional[dict]


class _Bad(Exception):
    def __init__(self, status: int, detail: str, problems: Optional[list] = None) -> None:
        super().__init__(detail)
        self.status, self.detail, self.problems = status, detail, problems


def _problems(exc: ValidationError) -> list[str]:
    return [f"{'.'.join(str(x) for x in e['loc'])}: {e['msg']}" for e in exc.errors()]


class HouseProgramStandIn:
    def __init__(self) -> None:
        self.requests: list[Request] = []
        self.enabled = False
        self.modes: list[dict] = []
        self.current_mode_id: Optional[str] = None
        self.manual = False
        self.source: Optional[str] = None
        self.seasons: list[dict] = []
        self.season_id: Optional[str] = None
        self.auto_seasons = True
        self.settings: dict[str, Any] = {"enabled": False}
        self.targets: dict[str, Any] = {"live": True, "fixtures": [], "categories": [],
                                        "hue_areas": [], "scenes": [], "color_sets": []}
        self.unreachable = False
        #: False: POST settings answers {} with no status, as a house
        #: program might that does not send one.
        self.settings_answer_has_status = True
        self._made = 0
        self._server: Optional[ThreadingHTTPServer] = None
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()

    # ── reaching it ─────────────────────────────────────────────────────────

    @property
    def port(self) -> int:
        assert self._server is not None
        return self._server.server_address[1]

    @property
    def address(self) -> str:
        """As the engine link settings' `house` key names it."""
        return f"{HOST}:{self.port}"

    def start(self) -> "HouseProgramStandIn":
        stand_in = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                stand_in._handle(self, "GET")

            def do_POST(self):
                stand_in._handle(self, "POST")

            def do_PUT(self):
                stand_in._handle(self, "PUT")

            def log_message(self, *args):
                return None

        self._server = ThreadingHTTPServer((HOST, 0), Handler)
        self._server.daemon_threads = True
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True,
                                        name="house-program-stand-in")
        self._thread.start()
        SERVING.add((HOST, self.port))
        return self

    def stop(self) -> None:
        if self._server is None:
            return
        SERVING.discard((HOST, self.port))
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5)
        self._server = None

    # ── what it says ────────────────────────────────────────────────────────

    def mode(self) -> Optional[dict]:
        return next((m for m in self.modes if m["id"] == self.current_mode_id), None)

    def season_status(self) -> dict:
        active = next((s for s in self.seasons if s["id"] == self.season_id), None)
        return {"season": None if active is None else {"id": active["id"], "name": active["name"]},
                "manual": self.season_id is not None, "auto_enabled": self.auto_seasons,
                "clock_season": None, "count": len(self.seasons)}

    def status(self) -> dict:
        mode = self.mode()
        out = status_of(None if mode is None else HouseMode(**mode), enabled=self.enabled)
        out.update(source=self.source, manual=self.manual, season=self.season_status())
        return out

    # ── answering ───────────────────────────────────────────────────────────

    def _handle(self, handler: BaseHTTPRequestHandler, method: str) -> None:
        path = handler.path.split("?", 1)[0]
        content_type = handler.headers.get_content_type()
        length = int(handler.headers.get("Content-Length") or 0)
        raw = handler.rfile.read(length) if length else b""
        try:
            body = json.loads(raw) if raw else None
        except ValueError:
            body = None
        with self._lock:
            self.requests.append(Request(method, path, content_type, body))
            try:
                status, out = self._answer(method, path, content_type, body)
            except _Bad as bad:
                status, out = bad.status, {"detail": bad.detail}
                if bad.problems is not None:
                    out["problems"] = bad.problems
        data = json.dumps(out).encode()
        handler.send_response(status)
        handler.send_header("Content-Type", "application/json")
        handler.send_header("Content-Length", str(len(data)))
        handler.end_headers()
        handler.wfile.write(data)

    def _answer(self, method: str, path: str, content_type: str,
                body: Optional[dict]) -> tuple[int, dict]:
        if not path.startswith(PREFIX):
            raise _Bad(404, "no such path")
        name = path[len(PREFIX):].strip("/")
        if self.unreachable:
            raise _Bad(503, "the engine is not answering")
        if method == "GET":
            reads = {
                "mode": self.status,
                "modes": lambda: {"modes": self.modes, "current_mode_id": self.current_mode_id},
                "seasons": lambda: {"seasons": self.seasons, "auto_enabled": self.auto_seasons,
                                    "active_season_id": self.season_id, "summary": None},
                "settings": lambda: {"settings": {**self.settings, "enabled": self.enabled}},
                "targets": lambda: self.targets,
            }
            if name not in reads:
                raise _Bad(404, "no such path")
            return 200, reads[name]()
        if content_type != "application/json":
            raise _Bad(415, "send the request as application/json")
        body = body if isinstance(body, dict) else {}
        writes = {"settings": self._settings, "mode": self._pick_mode, "season": self._pick_season,
                  "modes": self._save_mode, "seasons": self._save_season}
        if name not in writes:
            raise _Bad(404, "no such path")
        return writes[name](body)

    def _settings(self, body: dict) -> tuple[int, dict]:
        if list(body) != ["enabled"] or not isinstance(body["enabled"], bool):
            raise _Bad(422, "only enabled is changed here; the other settings come from "
                            "Disco Lights with each copy")
        self.enabled = body["enabled"]
        return 200, ({"lighting": self.status()} if self.settings_answer_has_status else {})

    def _pick_mode(self, body: dict) -> tuple[int, dict]:
        self.source = body.get("source") or "spectra"
        self.manual = self.source != "ha"
        if body.get("clear"):
            self.current_mode_id = None
            return 200, {"status": "cleared", "lighting": self.status()}
        wanted = str(body.get("mode") or "")
        found = next((m for m in self.modes if m["id"] == wanted
                      or m["name"].casefold() == wanted.casefold()), None)
        if found is None:
            return 404, {"status": "unknown_mode", "detail": f"no house mode called {wanted!r}"}
        status = "unchanged" if found["id"] == self.current_mode_id else "applied"
        self.current_mode_id = found["id"]
        return 200, {"status": status, "lighting": self.status()}

    def _pick_season(self, body: dict) -> tuple[int, dict]:
        out: dict[str, Any] = {}
        if body.get("auto") is not None:
            self.auto_seasons = bool(body["auto"])
            out["auto_enabled"] = self.auto_seasons
            if body.get("season") is None and not body.get("clear"):
                return 200, {"status": "applied", **out, "season": self.season_status()}
        if body.get("clear"):
            target = None
        else:
            wanted = str(body.get("season") or "")
            found = next((s for s in self.seasons if s["id"] == wanted
                          or s["name"].casefold() == wanted.casefold()), None)
            if found is None:
                return 404, {"status": "unknown_season", "detail": f"no season called {wanted!r}"}
            target = found["id"]
        status = "unchanged" if target == self.season_id else "applied"
        self.season_id = target
        return 200, {"status": status, **out, "season": self.season_status()}

    def _new_id(self, kind: str) -> str:
        self._made += 1
        return f"{kind}-{self._made}"

    def _save_mode(self, body: dict) -> tuple[int, dict]:
        record_id = body.get("id")
        changes = {k: v for k, v in body.items() if k != "id"}
        if record_id is None:
            stored: dict = {"id": self._new_id("mode")}
        else:
            stored = next((m for m in self.modes if m["id"] == record_id), None)
            if stored is None:
                raise _Bad(404, "no such mode")
        record = dict(stored)
        for key, value in changes.items():
            if key in ("flow", "transitions") and isinstance(value, dict):
                record[key] = {**(stored.get(key) or {}), **value}
            else:
                record[key] = value
        try:
            checked = HouseMode(**record).model_dump()
        except ValidationError as exc:
            raise _Bad(422, "the mode does not pass its checks", _problems(exc)) from None
        checked["id"] = record["id"]
        self.modes = [m for m in self.modes if m["id"] != checked["id"]] + [checked]
        return 200, {"mode": checked, "warnings": []}

    def _save_season(self, body: dict) -> tuple[int, dict]:
        from spectra.models.season import Season
        record_id = body.get("id")
        changes = {k: v for k, v in body.items() if k != "id"}
        if record_id is None:
            stored: dict = {"id": self._new_id("season")}
        else:
            stored = next((s for s in self.seasons if s["id"] == record_id), None)
            if stored is None:
                raise _Bad(404, "no such season")
        record = {**stored, **changes}
        try:
            checked = Season(**record).model_dump()
        except ValidationError as exc:
            raise _Bad(422, "the season does not pass its checks", _problems(exc)) from None
        checked["id"] = record["id"]
        self.seasons = [s for s in self.seasons if s["id"] != checked["id"]] + [checked]
        return 200, {"season": checked, "warnings": []}
