"""Emergency fix mode: option A's window, and option C's one command.

Report section 4, as he decided it on 2026-12-24: option A (Infinitary's own
"running as another user" runner, installed under javi and STOPPED by
default) opened by HIS PHONE TAP, time-boxed, self-closing, with option C's
`emergency run` built as the first resort to try before opening a window at
all.  Defaults he took: 2 hours, 8 hours maximum, only his tap opens it, and
the closing message carries the command count and the storage diff.

Four things make the window close itself, each independent of the others,
because a window he forgot about is the whole risk:

1. `RuntimeMaxSec=` on the runner unit — systemd enforces it whatever the
   service or the agent does;
2. a `systemd-run --on-active=` backstop that stops the unit at the
   deadline even if this service is not running then;
3. this service's own check, which closes a window whose deadline has
   passed on the next call of any kind;
4. `emergency open` refuses more than `emergency_max_hours`.

`emergency run` is honest about its limit: the deny-list catches the plain
forms of what must not happen and nothing more.  A crewmate that writes a
Python one-liner is not stopped, exactly as DJ is not stopped today.  That
is the same trust he already gives DJ, time-boxed and written down — not a
wall, and it is not described as one anywhere.
"""
import os
import shlex

from . import config as conf
from .core import TAP
from .errors import Failed, Refused
from .records import new_run_id, stamp, write_json_whole


def window_path(service):
    return os.path.join(service.config["state_dir"], "emergency.json")


def read_window(service):
    """The open window, or None.  A window whose deadline has passed is not
    open, whatever the file says."""
    try:
        with open(window_path(service)) as file:
            import json
            window = json.load(file)
    except (OSError, ValueError):
        return None
    if not isinstance(window, dict) or not window.get("open"):
        return None
    if float(window.get("until", 0)) <= service.system.now():
        return None
    return window


def expired_window(service):
    """A window the file still calls open whose deadline has gone."""
    try:
        with open(window_path(service)) as file:
            import json
            window = json.load(file)
    except (OSError, ValueError):
        return None
    if isinstance(window, dict) and window.get("open") \
            and float(window.get("until", 0)) <= service.system.now():
        return window
    return None


def commands_log(service):
    return os.path.join(service.config["public_dir"], "emergency-commands.log")


def count_commands(service, since):
    """How many commands the window recorded.

    Append-only and world-readable: this file is the record the hook writes
    to as well, so the closing message counts what the crewmate actually ran,
    not only what went through `emergency run`.
    """
    try:
        with open(commands_log(service)) as file:
            lines = file.read().splitlines()
    except OSError:
        return 0
    return sum(1 for line in lines if line[:25] >= stamp(since)[:25])


def record_command(service, context, command, result):
    line = " ".join((stamp(service.system.now()), context.user or "?", context.task or "-",
                     f"code={result.code}", service.clean(command)))
    try:
        fd = os.open(commands_log(service),
                     os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o644)
        with os.fdopen(fd, "a") as file:
            file.write(line[:2000] + "\n")
    except OSError:
        pass


def denied_because(command):
    """Why this command is refused, or None.

    Matched on the plain text, deliberately bluntly: a path or a program
    anywhere in the line is enough.  Advisory, and said so.
    """
    lowered = command.lower()
    for name in conf.EMERGENCY_DENIED:
        if name.lower() in lowered:
            return f"it names {name}, which the emergency deny-list refuses"
    return None


def handle(service, context, request):
    what = str(request.get("do") or "")
    if what == "open":
        return open_window(service, context, request)
    if what == "close":
        return close_window(service, context, request)
    if what == "run":
        return run_one(service, context, request)
    if what == "status":
        return window_status(service)
    raise Refused("emergency takes open, close, run or status")


def window_status(service):
    """What the window is, for anyone.  Reads, so no gate of its own."""
    window = read_window(service)
    return {"open": bool(window),
            "until": stamp(window["until"]) if window else None,
            "task": (window or {}).get("task"),
            "reason": (window or {}).get("reason"),
            "commands": count_commands(service, (window or {}).get("opened", 0)) if window else 0,
            "unit": service.config["emergency_unit"]}


def open_window(service, context, request):
    """Start the javi-side runner for a bounded number of hours.  His tap only."""
    default = float(service.config["emergency_default_hours"])
    most = float(service.config["emergency_max_hours"])
    try:
        hours = float(request.get("hours") or default)
    except (TypeError, ValueError):
        raise Refused("hours is a number") from None
    if not 0 < hours <= most:
        raise Refused(f"a window is between 0 and {most:g} hours; {hours:g} was asked for")
    reason = str(request.get("reason") or "").strip()
    if not reason:
        raise Refused("say why the window is needed; it goes on his phone and into the record")
    if read_window(service):
        raise Refused("a window is already open; close it first")
    service.authorize(context, TAP, f"emergency open {hours:g}h",
                      f"emergency access as javi for {hours:g} hours, for {context.task}: {reason}")
    unit = service.config["emergency_unit"]
    seconds = int(hours * 3600)
    plan = {"hours": hours, "unit": unit,
            "start": service.system.systemctl + ["start", unit],
            "runtime_max": service.system.systemctl + [
                "set-property", "--runtime", unit, f"RuntimeMaxSec={seconds}"],
            "backstop": service.system.systemd_run + [
                f"--on-active={seconds}", "--unit", "spectra-emergency-close",
                *service.system.systemctl, "stop", unit]}
    if context.dry:
        return {"dry_run": True, "would": plan}
    with service.only_one():
        snapshot = service.snapshot(context, f"emergency window: {reason}")
        with service.stepping(context, f"emergency open {hours:g}h", hours=hours) as info:
            # RuntimeMaxSec first: the cap must already be on the unit before
            # it starts, or a crash of this service leaves an uncapped runner.
            capped = service.system.run(plan["runtime_max"], timeout=60)
            info["cap_code"] = capped.code
            if not capped.ok:
                raise Failed(f"the window's time cap could not be set, so it was not opened: "
                             f"{service.clean(capped.err)[:200]}")
            started = service.system.run(plan["start"], timeout=120)
            info["code"] = started.code
            if not started.ok:
                raise Failed(f"the runner would not start: {service.clean(started.err)[:200]}")
            backstop = service.system.run(plan["backstop"], timeout=60)
            info["backstop_code"] = backstop.code
        window = {"open": True, "task": context.task, "user": context.user, "reason": reason,
                  "hours": hours, "opened": service.system.now(),
                  "until": service.system.now() + seconds, "snapshot": snapshot.get("snapshot"),
                  "unit": unit, "backstop": backstop.ok}
        write_json_whole(window_path(service), window)
        service.records.announce(
            context, "BEFORE",
            f"emergency access as javi is open for {hours:g} h ({reason}); it closes itself at "
            f"{stamp(window['until'])}")
    return {"opened": True, "until": stamp(window["until"]), "hours": hours,
            "snapshot": snapshot.get("snapshot"), "backstop": backstop.ok,
            "note": "move the task to the javi device in Infinitary; it stops itself at the cap"}


def close_window(service, context, request):
    """Stop the runner and tell him what happened.  No tap: closing is always allowed."""
    window = read_window(service) or expired_window(service)
    if not window:
        return {"closed": False, "why": "no window is open"}
    unit = service.config["emergency_unit"]
    if context.dry:
        return {"dry_run": True, "would": {"stop": service.system.systemctl + ["stop", unit]}}
    with service.only_one():
        with service.stepping(context, "emergency close") as info:
            stopped = service.system.run(service.system.systemctl + ["stop", unit], timeout=120)
            info["code"] = stopped.code
            service.system.run(service.system.systemctl + [
                "stop", "spectra-emergency-close.timer"], timeout=60)
        count = count_commands(service, window.get("opened", 0))
        diff = None
        if window.get("snapshot"):
            try:
                diff = service.diff(window["snapshot"])
            except Refused:
                diff = None
        changed = len((diff or {}).get("changed") or []) + len((diff or {}).get("added") or [])
        minutes = int((service.system.now() - window.get("opened", service.system.now())) / 60)
        words = (f"Emergency window closed at {stamp(service.system.now())[11:16]} "
                 f"after {minutes} min for {window.get('task')}: {count} commands recorded, "
                 f"{changed} stored files changed.")
        service.tap.message(words)
        service.records.announce(context, "END", words)
        window.update(open=False, closed=service.system.now(), commands=count, diff=diff)
        write_json_whole(window_path(service), window)
        run = {"id": new_run_id(service.system.now()), "kind": "emergency", "task": window.get("task"),
               "user": window.get("user"), "at": stamp(service.system.now()),
               "minutes": minutes, "commands": count, "diff": diff,
               "undo": {"action": "restore the snapshot", "snapshot": window.get("snapshot")}}
        service.records.save_run(run)
    return {"closed": True, "commands": count, "minutes": minutes, "diff": diff,
            "run": run["id"], "stopped": stopped.ok}


def close_if_expired(service, context):
    """Called on every request: a window whose deadline has gone is closed here.

    The third of the four independent closers.  It runs before the verb so a
    crewmate cannot keep a lapsed window alive by never asking about it.
    """
    if expired_window(service):
        try:
            return close_window(service, context, {})
        except Exception:
            return None
    return None


def run_one(service, context, request):
    """Option C: one command as javi, recorded, with the deny-list on it.

    The first resort before a window is opened, and deliberately the smaller
    hammer: no interactive shell, no working copy, no Infinitary tooling —
    one command, its output kept, every time his tap.
    """
    command = str(request.get("command") or "").strip()
    if not command:
        raise Refused("say the command")
    if len(command) > 4000:
        raise Refused("that command is too long to record in one line")
    denied = denied_because(command)
    if denied:
        raise Refused(f"refused: {denied}")
    try:
        argv = shlex.split(command)
    except ValueError:
        raise Refused("that command cannot be read as a command line") from None
    if not argv:
        raise Refused("say the command")
    service.authorize(context, TAP, "emergency run",
                      f"run one command as javi: {command[:200]}")
    if context.dry:
        return {"dry_run": True, "would": {"argv": argv, "cwd": service.config["repo"]}}
    with service.only_one(), service.stepping(context, "emergency run") as info:
        done = service.system.run(argv, cwd=service.config["repo"],
                                  timeout=service.config["command_timeout"])
        info["code"] = done.code
        record_command(service, context, command, done)
        run = {"id": new_run_id(service.system.now()), "kind": "emergency run",
               "task": context.task, "user": context.user, "at": stamp(service.system.now()),
               "command": service.clean(command), "code": done.code,
               "undo": {"action": "none: one command, whatever it did"}}
        service.records.save_run(run)
    return {"code": done.code, "out": service.clean(done.out)[-20000:],
            "err": service.clean(done.err)[-4000:], "run": run["id"]}
