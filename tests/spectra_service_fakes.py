"""Fakes for the Spectra service's tests: systemd, Home Assistant, the apps, his phone.

Not a test file.  Everything the service can touch outside its own folders
goes through `System`, `HA` and `Tap`, so swapping these three in is the
whole of the suite's isolation: a test cannot reach systemd, Home Assistant,
the live apps, the real `/proc`, the kiosk or the network, because there is
no other path to any of them.

`build_service` additionally points the repo, state and public folders at a
tmp_path, so nothing a test writes lands anywhere real.
"""
import json
import os
import uuid

from ops.spectra_service import config as conf
from ops.spectra_service.core import Service
from ops.spectra_service.records import Records
from ops.spectra_service.system import Result


class FakeSystem:
    """Every command and HTTP call, recorded; answers from canned replies.

    `commands` holds the argv of everything that was run, so a test can
    assert that a refused verb ran NOTHING — the strongest form of "it did
    not touch the live system".
    """

    systemctl = ["systemctl", "--user"]
    journalctl = ["journalctl", "--user"]
    git = ["git"]
    systemd_run = ["systemd-run", "--user"]
    docker = ["docker"]

    def __init__(self, now=1_800_000_000.0):
        self.commands = []
        self.requests = []
        self.headers = []            # one dict per HTTP call, in the order of `requests`
        self.replies = {}            # argv-prefix tuple -> Result, or a function of the argv
        self.http_replies = {}       # (method, url) -> (status, body)
        self.looked = []             # (url, headers) of every read of a strip or bridge
        self.lights = {}             # url -> (status, body), or a function of this system
        self.default = Result(0, "", "")
        self.clock = now
        self.slept = 0.0

    # Commands.

    def reply(self, prefix, result):
        self.replies[tuple(prefix)] = result

    def run(self, argv, cwd=None, timeout=120, stdin=None):
        argv = list(argv)
        self.commands.append(argv)
        best = None
        for prefix, result in self.replies.items():
            if tuple(argv[:len(prefix)]) == prefix and (best is None or len(prefix) > len(best[0])):
                best = (prefix, result)
        found = best[1] if best else self.default
        return found(argv) if callable(found) else found

    def ran(self, *words):
        """True when some command held all of these words."""
        return any(all(word in argv for word in words) for argv in self.commands)

    # The apps.

    def answer(self, method, url, status, body):
        self.http_replies[(method.upper(), url)] = (status, body)

    def answer_with(self, method, url, function):
        """For an answer that depends on what was asked before it."""
        self.http_replies[(method.upper(), url)] = function

    def http(self, method, url, body=None, timeout=30, headers=None):
        self.requests.append((method.upper(), url, body))
        self.headers.append(dict(headers or {}))
        found = self.http_replies.get((method.upper(), url), (404, {"detail": "not faked"}))
        return found() if callable(found) else found

    # The lights themselves.

    def look(self, url, headers=None, timeout=4):
        """A strip or bridge nobody faked does not answer, as one without power."""
        self.looked.append((url, dict(headers or {})))
        answer = self.lights.get(url, (0, "URLError"))
        return answer(self) if callable(answer) else answer

    # The clock.

    def now(self):
        return self.clock

    def monotonic(self):
        return self.slept     # moves with time passing only, never with the wall clock being set

    def sleep(self, seconds):
        self.slept += seconds
        self.clock += seconds

    def localtime(self, when=None):
        import time
        return time.localtime(self.clock if when is None else when)


class FakeHA:
    """The two switches and whatever was posted at Home Assistant."""

    def __init__(self, states=None):
        self.states = dict(states or {})
        self.posts = []

    def state(self, entity_id):
        return self.states.get(entity_id)

    def rest(self, method, path, body=None, timeout=60):
        self.posts.append((method, path, body))
        return 200, {}

    def socket(self, timeout=60):
        raise AssertionError("a test must never open a Home Assistant websocket")


class FakeTap:
    """His phone.  `allow` decides what a tap answers; every ask is recorded."""

    def __init__(self, allow=True):
        self.allow = allow
        self.asked = []
        self.messages = []

    def ask(self, context, what, words, timeout=None):
        self.asked.append((what, words))
        if self.allow is True:
            context.how = "tapped"
            context.tapped.add(what)
            return
        from ops.spectra_service.errors import Refused, Waiting
        raise (Refused("refused on the phone") if self.allow == "refuse"
               else Waiting("nobody answered on the phone"))

    def message(self, words):
        self.messages.append(words)
        return True


def build_service(tmp_path, system=None, ha=None, tap=None, **overrides):
    """A Service whose every folder is under tmp_path and whose every seam is fake."""
    repo = tmp_path / "repo"
    (repo / "storage" / "spectra").mkdir(parents=True, exist_ok=True)
    (repo / "docs" / "agents").mkdir(parents=True, exist_ok=True)
    settings = {
        **conf.DEFAULTS,
        "repo": str(repo),
        "state_dir": str(tmp_path / "state"),
        "public_dir": str(tmp_path / "public"),
        "testing_dir": str(tmp_path / "testing"),
        "channel_status": str(tmp_path / "parent-replies.status"),
        "key_file": str(tmp_path / "no-such-token"),
        "switch_token_file": str(tmp_path / "no-such-switch-token"),
        "player_watchdog_log": str(tmp_path / "watchdog.log"),
        "player_watchdog_saves": str(tmp_path / "diag"),
        # No absolute folder at all, so `files` cannot walk his real home.
        "files_absolute": [],
        "owner_user_id": "his-user-id",
        "health_gap": 0,
        **overrides,
    }
    os.makedirs(settings["testing_dir"], exist_ok=True)
    system = system or FakeSystem()
    ha = ha if ha is not None else FakeHA({conf.CREW_ACCESS: "on", conf.SLEEPING: "off"})
    service = Service(settings, system=system, ha=ha,
                      records=Records(settings, secrets_held=[]),
                      tap=tap if tap is not None else FakeTap())
    return service


def write_testing(service, state="open", until_in=3600, checked_ago=10):
    """The House testing switch's own state file, as House writes it."""
    now = service.system.now()
    path = os.path.join(service.config["testing_dir"], "state.json")
    with open(path, "w") as file:
        json.dump({"state": state, "until": now + until_in, "checked": now - checked_ago}, file)


def write_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as file:
        json.dump(data, file)


class CheckoutSystem(FakeSystem):
    """A FakeSystem whose git is git, on a small repository of its own.

    npm and vite are the stand-ins: like vite a build empties its own
    folder before it writes, and it writes what the page's source says, so a
    page on disk always tells which commit it was built at.  Source holding
    "syntax error" fails the build after the emptying.  Source holding "type
    error" fails tsc, which `npm run build` runs first, and vite builds it.
    """

    #: (where, command) -> the folder that build writes, and its source.
    BUILDS = {("web", "npm run build"): ("web/dist", "web/src/page.txt"),
              ("spectra/web", "npm run build"): ("spectra/web/dist", "spectra/web/src/page.txt"),
              ("spectra/web", "npx vite build -c vite.tv.config.ts"):
                  ("spectra/web/tv-dist", "spectra/web/src/tv/page.txt"),
              ("spectra/web", "npx vite build -c vite.guest.config.ts"):
                  ("spectra/web/guest-dist", "spectra/web/src/guest/page.txt")}
    SOURCES = {"web/src/page.txt": "web one", "spectra/web/src/page.txt": "spectra one",
               "spectra/web/src/tv/page.txt": "tv one", "spectra/web/src/guest/page.txt": "guest one",
               "spectra/engine.py": "one = 1\n", "requirements.txt": "markdown\n"}

    def __init__(self, repo):
        super().__init__()
        self.repo = repo
        self.builds = []
        repo.mkdir(parents=True)
        self.really("init", "-q", "-b", "master")
        (repo / ".gitignore").write_text("*dist*/\nstorage/\ndocs/\n")
        self.first = self.commit(self.SOURCES)
        self.live = self.first

    def really(self, *words):
        import subprocess
        env = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
        env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull)
        return subprocess.run(["git", "-c", "user.name=A Tester", "-c", "user.email=tester@example.com",
                               *words], cwd=self.repo, env=env, capture_output=True, text=True, timeout=60)

    def commit(self, files):
        """Commit these files on master and leave the checkout where it was."""
        at = self.really("rev-parse", "HEAD").stdout.strip()
        if at != "HEAD":
            self.really("checkout", "-q", "master")
        for name, text in files.items():
            path = self.repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        self.really("add", "-A")
        self.really("commit", "-q", "-m", "a change")
        made = self.really("rev-parse", "HEAD").stdout.strip()
        self.really("update-ref", "refs/remotes/origin/master", made)
        if at != "HEAD":
            self.really("checkout", "-q", "-B", "live", at)
        return made

    def page(self, dist):
        """What a browser is served from this built folder."""
        try:
            return (self.repo / dist / "index.html").read_text()
        except FileNotFoundError:
            return None

    def build(self, where, command):
        typed = [page.read_text() for page in (self.repo / where / "src").rglob("page.txt")]
        if command in ("npx tsc --noEmit", "npm run build") and any("type error" in text for text in typed):
            return Result(2, "page.txt(1,1): error TS2322: Type 'string' is not assignable to type 'number'.", "")
        if command == "npx tsc --noEmit":
            return Result(0, "", "")
        out, source = self.BUILDS[(where, command)]
        dist, source = self.repo / out, (self.repo / source).read_text()
        self.builds.append(out)
        dist.mkdir(exist_ok=True)
        for left in dist.iterdir():
            left.unlink()
        if "syntax error" in source:
            return Result(1, "", "syntax error in page.txt")
        (dist / "index.html").write_text(source)
        return Result(0, "", "")

    def run(self, argv, cwd=None, timeout=120, stdin=None):
        canned = super().run(argv, cwd, timeout, stdin)
        if argv[0] == "git":
            done = self.really(*argv[1:])
            return Result(done.returncode, done.stdout, done.stderr)
        if argv[0] in ("npm", "npx") and argv[:2] != ["npm", "ci"]:
            return self.build(os.path.relpath(cwd, self.repo), " ".join(argv))
        return canned


class SpeakerSystem(FakeSystem):
    """A FakeSystem with a snapserver behind its RPC address.

    It answers the six calls in the shapes of snapcast's own
    `doc/json_rpc_api/control.md`, errors included: an HTTP 200 with no
    `result`.  `docker restart snapserver` is the bad case the service is
    there for: the settings are gone, so every speaker comes back at 100,
    unmuted, in a group of its own on the first stream, each after its own
    `returns` seconds (None: never).  One that is off and was not `saved` is
    not known to the restarted server at all.
    """

    RPC = "http://127.0.0.1:1780/jsonrpc"

    def __init__(self, groups, streams=("Spotify", "TTS")):
        super().__init__()
        self.streams, self.speakers, self.groups, self.made = list(streams), {}, {}, 0
        self.up_at = 0.0            # the RPC answers from here on
        self.mute = set()           # RPC methods that answer an error
        for group in groups:
            held = self.new_group(group["stream"], group["muted"])
            for name, speaker in group["speakers"].items():
                self.speakers[name] = {"connected": True, "known": True, "saved": True, "returns": 2, "back": 0.0,
                                       **speaker, "group": held}

    def new_group(self, stream, muted=False):
        self.made += 1
        name = str(uuid.uuid5(uuid.NAMESPACE_URL, f"group/{self.made}"))
        self.groups[name] = {"stream_id": stream, "muted": muted}
        return name

    def run(self, argv, cwd=None, timeout=120, stdin=None):
        done = super().run(argv, cwd, timeout, stdin)
        if list(argv) == ["docker", "restart", "snapserver"]:
            self.up_at = self.clock + 1.4
            self.groups.clear()
            for speaker in self.speakers.values():
                speaker.update(percent=100, muted=False, group=self.new_group(self.streams[0]),
                               known=speaker["saved"],
                               back=None if speaker["returns"] is None else self.clock + speaker["returns"])
        return done

    def http(self, method, url, body=None, timeout=30, headers=None):
        if url != self.RPC:
            return super().http(method, url, body, timeout, headers)
        self.requests.append((method.upper(), url, body))
        self.headers.append(dict(headers or {}))
        if self.clock < self.up_at:
            return 0, "URLError"
        if body["method"] in self.mute:
            return 200, {"id": body["id"], "jsonrpc": "2.0", "error": {"code": -32603, "message": "Internal error"}}
        return 200, {"id": body["id"], "jsonrpc": "2.0",
                     "result": self.call(body["method"], body.get("params") or {})}

    def call(self, method, params):
        if method == "Client.SetVolume":
            self.speakers[params["id"]].update(params["volume"])
        elif method == "Group.SetMute":
            self.groups[params["id"]]["muted"] = params["mute"]
        elif method == "Group.SetStream":
            self.groups[params["id"]]["stream_id"] = params["stream_id"]
        elif method == "Group.SetClients":
            for name, speaker in self.speakers.items():
                if name in params["clients"]:
                    speaker["group"] = params["id"]
                elif speaker["group"] == params["id"]:
                    speaker["group"] = self.new_group(self.groups[params["id"]]["stream_id"])
        else:
            assert method == "Server.GetStatus", method
        used = {speaker["group"] for speaker in self.speakers.values()}
        self.groups = {name: group for name, group in self.groups.items() if name in used}
        return {"server": self.status()}

    def status(self):
        def shown(name, speaker):
            here = speaker["connected"] and speaker["back"] is not None and self.clock >= speaker["back"]
            return {"id": name, "connected": here, "host": {"name": name, "ip": "192.0.2.30"},
                    "config": {"instance": 1, "latency": 0, "name": speaker["name"],
                               "volume": {"percent": speaker["percent"], "muted": speaker["muted"]}}}
        return {"groups": [{"id": group, "name": "", **held,
                            "clients": [shown(name, speaker) for name, speaker in self.speakers.items()
                                        if speaker["group"] == group and speaker["known"]]}
                           for group, held in self.groups.items()],
                "streams": [{"id": name, "status": "playing"} for name in self.streams]}

    def together(self):
        """{speaker: (who it plays with, stream, group mute)}, whatever the
        groups are called now."""
        return {name: (sorted(other for other, row in self.speakers.items() if row["group"] == speaker["group"]),
                       self.groups[speaker["group"]]["stream_id"], self.groups[speaker["group"]]["muted"])
                for name, speaker in self.speakers.items()}
