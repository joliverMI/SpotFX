"""The service object: the gates, his yes, the records and the machine, in one place.

A verb is handed one of these and asks it for what it needs.  It holds no
verb logic itself, so the menu can be read in `verbs.py` without this file
and the gates can be read in `gates.py` without either.

Three levels of permission, and every verb declares exactly one:

* ``READ`` — nothing is changed.  The caller's account is the only gate.
* ``LIVE`` — crew access on, plus either the House testing switch open or
  his tap on this exact step (given at the call, or kept from a question
  asked just ahead that listed it: `KeptYes`), plus whatever the verb's own gates add.
* ``TAP`` — crew access on and HIS TAP, always, whatever the testing switch
  says.  The held-deploy list, the emergency window, `emergency run`, the
  music actions, the kiosk and `script --apply` are all this level,
  because each one is either his own list or something the testing switch
  was never meant to cover.

`status` is the one verb that answers while crew access is off, because a
crew that cannot see the switch's state cannot tell "off" from "broken".
"""
import contextlib
import hashlib
import json
import os
import re
import sys
import tarfile
import threading

from . import config as conf
from . import gates, records as records_mod, redact
from .errors import Busy, Refused, Waiting
from .ha import HA
from .system import System
from .tap import Tap

READ, LIVE, TAP = "read", "live", "tap"


def read_token(path):
    """A secret from its own file outside this repository, as (value, why not).

    Both secrets the service holds come through here: his Home Assistant
    token (`key_file`) and the engine switch's shared secret
    (`switch_token_file`).  The file is read through `gates.read_plain` with
    `private`, so a symlink, anything but a plain file, a file another
    account owns and a file with any group or other permission bit set are
    all not used.

    The value is "" whenever there is none to use.  `why` is None when the
    file was read or is simply absent, and otherwise the plain reason it was
    not used, naming no part of its content.  With no Home Assistant token
    every switch reads as unreadable, which the gates treat as closed, so
    the service degrades to refusing rather than to allowing.
    """
    try:
        return gates.read_plain(os.path.expanduser(path), whole=True, private=True).strip(), None
    except FileNotFoundError:
        return "", None
    except gates.NotPrivate as error:
        return "", str(error)
    except OSError as error:
        return "", f"it cannot be read ({error.strerror or error})"
    except UnicodeDecodeError:
        return "", "it is not text"


class KeptYes:
    """The one yes asked ahead of its steps (`switch.come_back_ask`).

    It names each step it covers and how many times, and one task and one
    account, and lasts a stated time from the moment it was given.  It lives in
    memory only: a service that restarts has lost it, and each step asks again.
    The time is `System.monotonic`'s, so neither a clock that is set back nor
    a suspended host can make a yes last longer.
    """

    def __init__(self, clock):
        self.clock = clock
        self.lock = threading.Lock()
        self.held = None        # ((task, account), until, how it was given, {step: times left})

    def keep(self, context, steps, seconds):
        with self.lock:
            self.held = (context.task, context.user), self.clock() + seconds, context.how, dict(steps)

    def _covering(self, context, step):
        """The live yes that still covers this step for this caller, or None.  Under the lock."""
        if self.held is None:
            return None
        caller, until, _how, steps = self.held
        covers = caller == (context.task, context.user) and steps.get(step, 0) > 0
        return self.held if covers and self.clock() < until else None

    def holds(self, context, step):
        """How the yes that covers this step was given, or None."""
        with self.lock:
            held = self._covering(context, step)
            return held[2] if held else None

    def use(self, context, step):
        """Spend one of this step's times.  False when the yes did not cover it."""
        with self.lock:
            held = self._covering(context, step)
            if held:
                held[3][step] -= 1
            return held is not None

    def end(self, step):
        """This step needs no further yes, whatever times it had left."""
        with self.lock:
            if self.held:
                self.held[3].pop(step, None)

    def only(self, step):
        """Nothing but this step, with the times it has left, is still covered."""
        with self.lock:
            if self.held:
                left = self.held[3].get(step, 0)
                self.held[3].clear()
                self.held[3][step] = left

    def drop(self):
        with self.lock:
            self.held = None


class Service:
    def __init__(self, config, system=None, ha=None, records=None, tap=None):
        self.config = config
        self.system = system or System()
        self.token, why = read_token(config["key_file"])
        if why:
            print(f"the Home Assistant token in {config['key_file']} is not used: {why}. Every "
                  "switch reads as unreadable until the file is put right and the service "
                  "restarted", file=sys.stderr, flush=True)
        self.ha = ha if ha is not None else HA(config["ha_url"], self.token)
        self.records = records if records is not None else records_mod.Records(
            config, secrets_held=[self.token])
        self.tap = tap if tap is not None else Tap(self.ha, config, self.records, self.system.now)
        self.run_lock = threading.Lock()
        self.asking_room = False     # true while Spectra has a take of ours to answer (take.py)
        self.kept = KeptYes(self.system.monotonic)

    # What the world says right now.

    @property
    def dry(self):
        """Global dry-run mode: nothing live happens, whatever is asked."""
        return bool(self.config.get("dry_run"))

    def crew_access(self):
        return self.ha.state(conf.CREW_ACCESS)

    def asleep(self):
        """True, False, or None when the sleeping switch cannot be read."""
        state = self.ha.state(conf.SLEEPING)
        return None if state not in ("on", "off") else state == "on"

    def testing(self):
        """(open, why) for the House testing switch, judged as gate.py judges it."""
        return gates.judge_testing(gates.read_testing(self.config["testing_dir"]),
                                   self.system.now(), self.asleep())

    def ownership(self):
        status, body = self.system.http("GET", self.config["spectra_url"] + "/api/ownership")
        return body if status == 200 and isinstance(body, dict) else None

    def liveness(self):
        status, body = self.system.http("GET", self.config["spectra_url"] + "/api/liveness")
        return body if status == 200 and isinstance(body, dict) else None

    # His yes.

    def fingerprint(self, step):
        """What a step is called in the record, short and stable."""
        return "sp-" + hashlib.sha256(step.encode()).hexdigest()[:8]

    def authorize(self, context, level, step, words):
        """Return when this may go ahead; raise with the honest reason when not.

        `step` names the thing exactly (it is what the fingerprint is taken
        from); `words` is the sentence his phone shows.
        """
        if level == READ:
            return
        gates.require_access(self.crew_access())
        if context.dry or self.dry:
            context.dry = True
            context.how = "dry run"
            return
        mark = self.fingerprint(step)
        if step in context.tapped:
            return
        if level == TAP:
            self.tap.ask(context, step, f"{context.task}: {words}")
            gates.require_access(self.crew_access())   # read again: it may have gone off while he thought
            return
        open_now, why = self.testing()
        if open_now:
            context.how = "testing open"
            return
        asleep = self.asleep()
        if asleep is not False:
            raise Waiting(
                f"{why}; the house is sleeping or cannot be read, so the phone is not asked. "
                f"Ask in the testing panel with [{mark}] in the step.")
        how = self.kept.holds(context, step)
        if how:
            context.how = f"kept yes ({how})"
            return
        self.tap.ask(context, step, f"{context.task}: {words}")
        gates.require_access(self.crew_access())

    @contextlib.contextmanager
    def only_one(self):
        """One live run at a time.  A second caller is told so rather than
        left waiting, because whatever allowed it would be stale by the time
        it ran."""
        if not self.run_lock.acquire(blocking=False):
            raise Busy("another run is under way; send this again when it has finished")
        try:
            yield
        finally:
            self.run_lock.release()

    # The record around a live step.

    def unit_out(self, units, since_us):
        """Seconds the program was down, from the unit's own stop and start times."""
        longest, now_us = 0.0, self.system.now() * 1e6
        for unit in units:
            done = self.system.run(self.system.systemctl + [
                "show", "-p", "InactiveEnterTimestampMonotonic",
                "-p", "ActiveEnterTimestampMonotonic", f"{unit}.service"], timeout=30)
            shown = dict(line.split("=", 1) for line in done.out.splitlines() if "=" in line)
            try:
                stopped = int(shown["InactiveEnterTimestampMonotonic"])
                started = int(shown["ActiveEnterTimestampMonotonic"])
            except (KeyError, ValueError):
                continue
            if not done.ok or stopped < since_us:
                continue
            longest = max(longest, ((started if started >= stopped else now_us) - stopped) / 1e6)
        return longest

    @contextlib.contextmanager
    def stepping(self, context, name, units=(), **more):
        """Write one steps line for whatever runs inside, with the switch as
        it read at the time and the seconds the program was out."""
        info = {"result": "done", **more}
        start = self.system.now()
        try:
            info["switch"] = gates.switch_word(*self.testing())
        except Exception:
            info["switch"] = "not read"
        try:
            yield info
        except BaseException as error:
            info["result"] = f"failed: {type(error).__name__}"
            raise
        finally:
            end = self.system.now()
            try:
                out = self.unit_out(units, start * 1e6) if units else end - start
            except Exception:
                out = None
            self.records.step(context, name, start, end, out, **info)

    # Storage snapshots: taken before anything that can change his data.

    def storage_files(self):
        """The data files a snapshot holds: `storage/spectra/*.json` and
        `storage/*.json` in the live checkout, nothing below them."""
        repo = self.config["repo"]
        found = []
        for folder in (os.path.join(repo, "storage"), os.path.join(repo, "storage", "spectra")):
            try:
                names = sorted(os.listdir(folder))
            except OSError:
                continue
            for name in names:
                path = os.path.join(folder, name)
                if name.endswith(".json") and os.path.isfile(path):
                    found.append(path)
        return found

    def snapshot(self, context, note=""):
        """A tar of his stored data, kept in the service's own state folder."""
        snapshot_id = records_mod.new_snapshot_id(self.system.now())
        path = os.path.join(self.records.snapshots, snapshot_id + ".tar")
        files = self.storage_files()
        if context.dry or self.dry:
            return {"snapshot": snapshot_id, "files": len(files), "dry_run": True}
        with tarfile.open(path, "w") as tar:
            for name in files:
                tar.add(name, arcname=os.path.relpath(name, self.config["repo"]))
        records_mod.write_json_whole(path + ".json", {
            "id": snapshot_id, "at": records_mod.stamp(self.system.now()), "task": context.task,
            "note": note, "files": [os.path.relpath(f, self.config["repo"]) for f in files],
            "sha256": {os.path.relpath(f, self.config["repo"]): file_sha(f) for f in files}})
        return {"snapshot": snapshot_id, "files": len(files)}

    def snapshot_facts(self, snapshot_id):
        if not re.fullmatch(r"s-[0-9a-f-]{1,40}", str(snapshot_id)):
            raise Refused("that is not a snapshot id")
        try:
            with open(os.path.join(self.records.snapshots, snapshot_id + ".tar.json")) as file:
                return json.load(file)
        except FileNotFoundError:
            raise Refused(f"there is no snapshot {snapshot_id}") from None
        except ValueError:
            raise Refused(f"the record of snapshot {snapshot_id} cannot be read") from None

    def diff(self, first, second=None):
        """What changed between a snapshot and another, or between a snapshot
        and the files as they are now.  File names and hashes only: the diff
        goes to his phone and to a world-readable log, so it never carries a
        line of his data."""
        before = self.snapshot_facts(first)["sha256"]
        if second is None:
            after = {os.path.relpath(f, self.config["repo"]): file_sha(f) for f in self.storage_files()}
            against = "now"
        else:
            after, against = self.snapshot_facts(second)["sha256"], second
        changed = sorted(name for name in set(before) & set(after) if before[name] != after[name])
        return {"from": first, "to": against,
                "changed": changed,
                "added": sorted(set(after) - set(before)),
                "removed": sorted(set(before) - set(after))}

    # Talking to the two apps.

    def app_url(self, app):
        if app not in ("spectra", "spotfx"):
            raise Refused("name spectra or spotfx")
        return self.config[f"{app}_url"]

    def switch_token(self):
        """The shared secret Disco Lights' stand-down and come-back routes
        check, read at call time from its own file, as `read_token` answers
        it: (value, why not).

        Every value read is added to the secrets every record and answer is
        scrubbed with, before it is used, so it is hidden by value wherever
        it could turn up afterwards.
        """
        token, why = read_token(self.config["switch_token_file"])
        if token and token not in self.records.secrets:
            self.records.secrets.append(token)
        return token, why

    def clean(self, value):
        return redact.scrub(value, [self.token, *self.records.secrets])


def file_sha(path):
    digest = hashlib.sha256()
    try:
        with open(path, "rb") as file:
            for block in iter(lambda: file.read(1 << 20), b""):
                digest.update(block)
    except OSError:
        return "unreadable"
    return digest.hexdigest()
