"""What the service writes down, and where.

Four records, all of them redacted through `redact.scrub` before a byte is
written:

* `requests.log` in the public folder: one line per call, whoever made it
  and whatever came of it.  World-readable, so the crew can read its own
  history without a verb.
* `steps.log` in the public folder: one JSON line per restart, deploy,
  rollback, room take or release, script, music action, kiosk update,
  emergency window, stand-down and come-back, with the start, the end, the
  seconds the program was out and what allowed it.
* a run record per change, in the private state folder, holding what it did
  and how to undo it.
* the announcements copy: BEFORE / START / END / RELEASE appended to
  `/home/javi/fleet-spotfx/state/parent-replies.status`, so a crew action in
  his physical room reaches firstmate and the Admiral the same way a
  crewmate's own announcement does (fleet AGENTS.md section 9).

A record that cannot be written never stops the step it describes, with one
exception: an approval that cannot be written down is a step that does not
run, so `Records.log` raises.  Everything else is best effort.
"""
import json
import os
import secrets
import sys
import threading
import time

from . import redact


def stamp(when=None):
    return time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(when))


def new_run_id(now=None):
    return f"r-{int(time.time() if now is None else now):x}-{secrets.token_hex(4)}"


def new_snapshot_id(now=None):
    return f"s-{int(time.time() if now is None else now):x}-{secrets.token_hex(4)}"


def write_json_whole(path, data, mode=0o600):
    """Moved into place whole, never rewritten where a reader sees it empty."""
    new = f"{path}.{secrets.token_hex(4)}"
    try:
        with os.fdopen(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode), "w") as file:
            json.dump(data, file, indent=2, sort_keys=True)
        os.replace(new, path)
    except BaseException:
        try:
            os.unlink(new)
        except OSError:
            pass
        raise


class Records:
    def __init__(self, config, secrets_held=()):
        self.config = config
        self.secrets = [value for value in secrets_held if value]
        self.lock = threading.Lock()
        self.public = config["public_dir"]
        self.runs = os.path.join(config["state_dir"], "runs")
        self.snapshots = os.path.join(config["state_dir"], "snapshots")
        for folder, mode in ((self.public, 0o755), (self.runs, 0o700), (self.snapshots, 0o700)):
            try:
                os.makedirs(folder, mode=mode, exist_ok=True)
            except OSError as error:
                print(f"records: {folder}: {error}", file=sys.stderr, flush=True)

    def clean(self, value):
        return redact.scrub(value, self.secrets)

    # requests.log

    def log(self, context, action, what, outcome):
        """One line.  Raises when it cannot be written: a step whose record
        does not land must not go ahead."""
        step = " ".join(str(self.clean(f"{action} {what}")).splitlines())
        said = " ".join(str(self.clean(outcome)).splitlines())
        line = " ".join((stamp(), context.user or "?", context.task or "-", step[:300], "->", said))[:600]
        with self.lock:
            fd = os.open(os.path.join(self.public, "requests.log"),
                         os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o644)
            with os.fdopen(fd, "a") as file:
                file.write(line + "\n")
        return line

    # steps.log

    def step(self, context, name, start, end, out=None, **more):
        """One JSON line.  Never raises."""
        entry = {"time": stamp(end), "task": context.task, "step": name, "start": stamp(start),
                 "end": stamp(end), "out": None if out is None else round(out, 1),
                 "via": "spectra service", "user": context.user,
                 "allowed": context.how or "-", **more}
        line = json.dumps(self.clean(entry), separators=(",", ":"), sort_keys=True)
        try:
            fd = os.open(os.path.join(self.public, "steps.log"),
                         os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o644)
            with os.fdopen(fd, "a") as file:
                file.write(line + "\n")
        except OSError as error:
            print(f"steps: {error}", file=sys.stderr, flush=True)
            return None
        return entry

    # run records

    def save_run(self, record):
        write_json_whole(os.path.join(self.runs, record["id"] + ".json"), self.clean(record))
        return record["id"]

    def load_run(self, run_id):
        import re

        from .errors import Refused
        if not re.fullmatch(r"r-[0-9a-f-]{1,40}", str(run_id)):
            raise Refused("that is not a run id")
        try:
            with open(os.path.join(self.runs, run_id + ".json")) as file:
                return json.load(file)
        except FileNotFoundError:
            raise Refused(f"there is no run {run_id}") from None
        except ValueError:
            raise Refused(f"the record of run {run_id} cannot be read") from None

    def list_runs(self, limit=50):
        try:
            names = sorted(os.listdir(self.runs), reverse=True)
        except OSError:
            return []
        return [name.removesuffix(".json") for name in names if name.endswith(".json")][:limit]

    # the announcements copy

    def announce(self, context, event, words):
        """BEFORE / START / END / RELEASE for an action in his physical room,
        and NOTE for what a room take's deadline found on its own (take.py).

        Written as one line in the channel copy's own shape, so firstmate
        reads a crew action exactly as it reads a crewmate's.  Best effort:
        the room action is not held up by a file that will not open, but the
        failure is said in the answer the crew gets back.
        """
        words = " ".join(str(self.clean(words)).splitlines())
        line = f"{event}: [spectra service] {context.task} {words}"
        try:
            fd = os.open(self.config["channel_status"],
                         os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o664)
            with os.fdopen(fd, "a") as file:
                file.write(line + "\n")
            return True
        except OSError as error:
            print(f"announce: {error}", file=sys.stderr, flush=True)
            return False
