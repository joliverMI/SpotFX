"""The one seam between the service and the machine.

Every command the service runs, every HTTP call it makes to the two apps,
and the clock it reads go through a `System`.  The tests pass a `FakeSystem`
instead (`tests/spectra_service_fakes.py`), which is why no test can reach
systemd, Home Assistant, the live apps or the real network — there is no
second path to them.

A verb never builds a `subprocess` call of its own.  If one did, the fakes
would not see it and the test suite's isolation would be a hope rather than
a property.
"""
import http.client
import json
import ssl
import subprocess
import time
import urllib.error
import urllib.request


class Result:
    """What a command left behind."""

    def __init__(self, code, out="", err=""):
        self.code, self.out, self.err = code, out, err

    @property
    def ok(self):
        return self.code == 0

    def as_dict(self):
        return {"code": self.code, "out": self.out, "err": self.err}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class System:
    """The real machine."""

    def __init__(self, systemctl=("systemctl", "--user"), journalctl=("journalctl", "--user"),
                 git=("git",), systemd_run=("systemd-run", "--user"), docker=("docker",)):
        self.systemctl = list(systemctl)
        self.journalctl = list(journalctl)
        self.git = list(git)
        self.systemd_run = list(systemd_run)
        self.docker = list(docker)

    # Commands.

    def run(self, argv, cwd=None, timeout=120, stdin=None):
        """Run one command and return its Result.  Never raises for a non-zero
        exit: a verb decides what a failure means."""
        try:
            done = subprocess.run(argv, cwd=cwd, timeout=timeout, input=stdin,
                                  capture_output=True, text=True, check=False)
        except FileNotFoundError:
            return Result(127, "", f"{argv[0]}: not found")
        except subprocess.TimeoutExpired:
            return Result(124, "", f"timed out after {timeout}s")
        except OSError as error:
            return Result(126, "", f"{type(error).__name__}: {error}")
        return Result(done.returncode, done.stdout or "", done.stderr or "")

    # The two apps.

    def http(self, method, url, body=None, timeout=30, headers=None):
        """(status, parsed JSON or text) from Spectra or SpotFX on loopback.

        A call that carries `Authorization` follows no redirect: urllib
        copies every header but the body's onto the redirected request, so a
        redirect would hand the bearer to wherever it pointed.  The 3xx
        comes back as the status instead.
        """
        data = None
        head = dict(headers or {})
        if body is not None:
            data = json.dumps(body).encode()
            head["Content-Type"] = "application/json"
        handlers = [urllib.request.ProxyHandler({})]
        if any(name.lower() == "authorization" for name in head):
            handlers.append(NoRedirect())
        return self._ask(handlers, urllib.request.Request(url, data=data, headers=head, method=method), timeout)

    # The lights themselves.

    def look(self, url, headers=None, timeout=4):
        """(status, parsed JSON or text) from one strip or Hue bridge.

        It sends a GET and nothing else, so nothing that comes through here
        can change a light.  A bridge signs its own certificate, which is
        therefore not checked, as in Spectra's own calls to it; and no
        redirect is followed, so the bridge's key goes to the bridge only.
        """
        unchecked = ssl.create_default_context()
        unchecked.check_hostname = False
        unchecked.verify_mode = ssl.CERT_NONE
        handlers = [urllib.request.ProxyHandler({}), NoRedirect(),
                    urllib.request.HTTPSHandler(context=unchecked)]
        return self._ask(handlers, urllib.request.Request(url, headers=dict(headers or {}), method="GET"),
                         timeout)

    @staticmethod
    def _ask(handlers, request, timeout):
        opener = urllib.request.build_opener(*handlers)
        try:
            with opener.open(request, timeout=timeout) as answer:
                status, text = answer.status, answer.read().decode(errors="replace")
        except urllib.error.HTTPError as error:
            status, text = error.code, error.read().decode(errors="replace")
        except (OSError, ValueError, http.client.HTTPException) as error:
            return 0, f"{type(error).__name__}"
        try:
            return status, json.loads(text)
        except ValueError:
            return status, text

    # The clock.  One place, so a test can hold time still.

    def now(self):
        return time.time()

    def monotonic(self):
        # Not time.monotonic(): on Linux that one stands still while the host is suspended.
        return time.clock_gettime(time.CLOCK_BOOTTIME)

    def sleep(self, seconds):
        time.sleep(seconds)

    def localtime(self, when=None):
        return time.localtime(self.now() if when is None else when)
