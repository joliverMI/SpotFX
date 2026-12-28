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

    def http(self, method, url, body=None, timeout=30, headers=None):
        self.requests.append((method.upper(), url, body))
        self.headers.append(dict(headers or {}))
        return self.http_replies.get((method.upper(), url), (404, {"detail": "not faked"}))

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
