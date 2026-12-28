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
    "syntax error" fails the build after the emptying.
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
        if argv[0] in ("npm", "npx") and argv[:2] != ["npm", "install"]:
            return self.build(os.path.relpath(cwd, self.repo), " ".join(argv))
        return canned
