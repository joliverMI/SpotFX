"""The loopback door: one address, one method, one header, one task id.

`POST /v1` on 127.0.0.1:8742 and nothing else.  Three things have to be true
before a request is even read:

* the kernel says the other end is `infinitary` or `javi` (`peer.py`);
* the request carries `X-Spectra-Service: 1`, which a page in his browser
  cannot add without a preflight that fails here, so a web page he opens
  cannot drive the service;
* the request names a task like `SPEC-12`, so every line in every record
  points back at a piece of work.

Every answer is JSON with `ok` and `status`, and `status` is one of the four
words `errors.py` defines.  A crash still answers and still leaves a line.
"""
import http.server
import json
import os
import re
import select
import socket
import sys
import threading
import time

from . import emergency, take, verbs
from .config import load_config
from .core import Service
from .errors import Context, Refused
from .ha import HAError
from .pages import finish_swaps
from .peer import peer_user

TASK = re.compile(r"[A-Z]{2,8}-\d{1,6}")
MOST = 2_000_000


def still_there(connection):
    """Whether whoever asked is still on the other end.

    A tap that waits ten minutes for his phone must not run its step for a
    crewmate that gave up and went away.
    """
    def alive():
        try:
            if select.select([connection], [], [], 0)[0]:
                return connection.recv(1, socket.MSG_PEEK) != b""
            return True
        except OSError:
            return False
    return alive


class Handler(http.server.BaseHTTPRequestHandler):
    server_version = "spectra-service"

    def log_message(self, *args):
        pass          # the service writes its own record; this would duplicate it unredacted

    def answer(self, status, body):
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def caller(self):
        service = self.server.service
        user = peer_user(self.client_address, self.server.server_port)
        if user not in service.config["users"]:
            service.records.log(Context(user or "?", "-"), self.command, self.path,
                                "refused: this account")
            self.answer(403, {"ok": False, "status": "refused",
                              "message": "this account may not use the service"})
            return None
        return user

    def do_GET(self):
        """Nothing is read over GET: every verb is a POST with a task id."""
        if self.caller():
            self.answer(404, {"ok": False, "status": "refused",
                              "message": "POST /v1 with X-Spectra-Service: 1"})

    def do_POST(self):
        user = self.caller()
        if not user:
            return
        service = self.server.service
        if self.path != "/v1" or self.headers.get("X-Spectra-Service") != "1":
            service.records.log(Context(user, "?"), "POST", self.path, "refused: no such address")
            return self.answer(404, {"ok": False, "status": "refused", "message": "no such address"})
        try:
            size = int(self.headers.get("Content-Length", 0))
            if not 0 < size <= MOST:
                raise ValueError
            request = json.loads(self.rfile.read(size))
            action = str(request["action"])
            task = str(request.get("task", ""))
            if not TASK.fullmatch(task):
                service.records.log(Context(user, "-"), action, "", "refused: no task named")
                return self.answer(400, {"ok": False, "status": "refused",
                                         "message": "name the task, like SPEC-12"})
        except (ValueError, KeyError, TypeError, AttributeError):
            service.records.log(Context(user, "-"), "?", "", "refused: unreadable request")
            return self.answer(400, {"ok": False, "status": "refused",
                                     "message": "the request cannot be read"})
        context = Context(user, task, request.get("ask"), still_there(self.connection),
                          dry=bool(request.get("dry_run")) or service.dry)
        try:
            # A lapsed emergency window closes here, before anything else runs.
            emergency.close_if_expired(service, context)
        except Exception:
            pass
        try:
            result = verbs.handle(service, context, action, request)
            service.records.log(context, action, request_words(request),
                                "dry run" if context.dry else "done")
            self.answer(200, {"ok": True, "status": "done", **result})
        except Refused as error:
            service.records.log(context, action, request_words(request), f"{error.status}: {error}")
            self.answer(200, {"ok": False, "status": error.status, "message": str(error)})
        except HAError as error:
            service.records.log(context, action, request_words(request), f"failed: {error}")
            self.answer(200, {"ok": False, "status": "failed", "message": str(error)})
        except Exception as error:      # a crash still answers and still leaves a line
            service.records.log(context, action, request_words(request),
                                f"failed: {type(error).__name__}")
            print(f"{action}: {type(error).__name__}: {error}", file=sys.stderr, flush=True)
            self.answer(500, {"ok": False, "status": "failed",
                              "message": f"the service hit {type(error).__name__}"})


def request_words(request):
    """What a request touched, for its one line in the record.  Values are
    left out: the line is world-readable."""
    parts = [request.get(key) for key in
             ("do", "target", "unit", "name", "commit", "run", "snapshot", "path", "method",
              "app", "under", "find", "pr", "hours", "switch")]
    return " ".join(str(part) for part in parts if part not in (None, ""))[:300]


class Server(http.server.ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, service):
        self.service = service
        super().__init__(("127.0.0.1", service.config["port"]), Handler)


def keep_public_files(service):
    """`/var/tmp` forgets a file nobody has touched for 30 days, and the
    crew reads the logs from there."""
    public = service.config["public_dir"]
    try:
        os.makedirs(public, mode=0o755, exist_ok=True)
        if os.path.islink(public) or os.lstat(public).st_uid != os.getuid():
            raise OSError(f"{public} is not this account's folder")
        os.chmod(public, 0o755)
        for name in ("requests.log", "steps.log", "emergency-commands.log"):
            path = os.path.join(public, name)
            if os.path.exists(path):
                os.utime(path)
    except OSError as error:
        print(f"public files: {error}", file=sys.stderr, flush=True)


def keeper(service):
    while True:
        keep_public_files(service)
        time.sleep(3600)


def watchdog(service):
    """The fourth closer: a window whose deadline passed while nobody called."""
    while True:
        time.sleep(60)
        try:
            emergency.close_if_expired(service, Context("javi", "SPEC-0"))
        except Exception as error:
            print(f"emergency watch: {type(error).__name__}: {error}", file=sys.stderr, flush=True)


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    path = os.environ.get("SPECTRA_SERVICE_CONFIG",
                          os.path.expanduser("~/.config/spectra-service/config.json"))
    config = load_config(path)
    if "--dry-run" in argv:
        config["dry_run"] = True
    service = Service(config)
    keep_public_files(service)
    try:
        server = Server(service)
    except OSError as error:
        print(f"spectra service: could not bind 127.0.0.1:{config['port']}: {error}",
              file=sys.stderr, flush=True)
        raise
    # After the port is held: a second copy of the service, started by
    # mistake, must not take the first one's swap for one left unfinished.
    finish_swaps(service)
    threading.Thread(target=keeper, args=(service,), daemon=True).start()
    threading.Thread(target=watchdog, args=(service,), daemon=True).start()
    # Its own thread: a release waits for Spectra to answer, and the
    # emergency window's closer must not wait with it.
    threading.Thread(target=take.watch, args=(service,), daemon=True).start()
    print(f"spectra service on 127.0.0.1:{server.server_port}"
          f"{' (dry run: nothing live happens)' if service.dry else ''}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
