"""Recreating the music player's container, and saying so only when it happened.

The runbook's step for a player that says playing without sound: save its
state, then recreate that one container.  `spotify-watchdog.service` does the
same on its own when it finds the fault; restarting that unit recreates
nothing, so this call never goes through it.

The watchdog's limits (one recreate in 10 minutes, three in an hour) do not
know about this call, so the call keeps out of its way: `held_off` refuses for
10 minutes after a recreate of the watchdog's own.

What the call answers is read back from docker, never taken from the exit
code of the command that was meant to do it.
"""
import json
import os
import re
import time

from . import config as conf
from . import gates
from .errors import Failed, Refused
from .records import stamp

#: The watchdog's log holds 1 MiB before it rolls over.
LOG_MOST = 2_000_000

#: Its log line for each of its two kinds of recreate, a silent player and a
#: playlist that ran out, and how the save it takes just before gives the
#: reason.  A save made by hand, this call's own included, says "hand restart".
LOGGED = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d),\d+ [A-Z]+ "
                    r"(?:RECOVERY: recreating|QUIET RESTART: playlist end)", re.M)
SAVED = ("watchdog rebuild", "quiet restart")


def not_done(service):
    return (f"the music will not resume until someone selects the {service.config['player_source']} "
            "source and presses play in Home Assistant; this call does neither")


def logged(service):
    """When the watchdog's log says it recreated the player, or None when the
    log cannot be read.  A log that has just rolled over has them in `.1`."""
    path, seen = service.config["player_watchdog_log"], []
    for name in (path + ".1", path):
        try:
            text = gates.read_plain(name, LOG_MOST, whole=True)
        except (OSError, ValueError):
            if name == path:
                return None
            continue
        seen += [time.mktime(time.strptime(at, "%Y-%m-%d %H:%M:%S")) for at in LOGGED.findall(text)]
    return seen


def saved(service):
    """When the watchdog saved the player's state before a recreate of its
    own, or None when its saves cannot be read."""
    folder, seen = service.config["player_watchdog_saves"], []
    try:
        names = os.listdir(folder)
    except OSError:
        return None
    for name in names:
        try:
            meta = json.loads(gates.read_plain(os.path.join(folder, name, "meta.json")))
            if str(meta["reason"]).startswith(SAVED):
                seen.append(float(meta["saved_at_epoch"]))
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return seen


def held_off(service):
    """Why the player is not recreated now, or None when it may be.  Either
    record is enough to go by; with neither, it is not known and refused."""
    records = [seen for seen in (logged(service), saved(service)) if seen is not None]
    if not records:
        return ("neither the player watchdog's log nor its saves can be read, so it is not known whether "
                "it recreated the player in the last 10 minutes, and nothing is recreated")
    now = service.system.now()
    recent = [at for seen in records for at in seen if now - conf.PLAYER_REST < at <= now]
    if not recent:
        return None
    return (f"spotify-watchdog recreated the player at {stamp(max(recent))}, and the player is not recreated "
            f"again within 10 minutes of that: ask after {stamp(max(recent) + conf.PLAYER_REST)}")


def recreate_argv(service):
    return service.system.docker + [
        "compose", "--project-directory", service.config["player_compose_dir"],
        "up", "-d", "--no-deps", "--no-build", "--force-recreate", conf.PLAYER]


def container(service):
    """The player's container: {"id", "state"}, both None when there is no
    such container, or None when docker did not answer.

    `docker ps` rather than `docker inspect`: inspect ends with an error both
    for a container that is not there and for a docker that does not answer.
    """
    done = service.system.run(service.system.docker + [
        "ps", "-a", "--no-trunc", "--filter", f"name=^/{conf.PLAYER}$",
        "--format", "{{.ID}} {{.State}}"], timeout=30)
    if not done.ok:
        return None
    lines = done.out.split("\n")
    found, _, state = lines[0].strip().partition(" ")
    return {"id": found or None, "state": state.strip() or None}


def save_diagnostics(service, context):
    """The watchdog program's own dated save, taken first because a recreate
    destroys what it reads.  A save that fails never holds up the repair; the
    answer says which it was.
    """
    done = service.system.run(
        ["/usr/bin/python3", service.config["player_watchdog"], "--save-diag",
         f"Spectra service, {context.task}"], timeout=conf.PLAYER_SAVE_WAIT)
    return "saved" if done.ok else f"not saved: {last_line(service, done) or f'code {done.code}'}"


def last_line(service, done):
    lines = [line.strip() for line in (done.err or done.out).splitlines() if line.strip()]
    return service.clean(lines[-1])[:200] if lines else ""


def recreate(service, context, info):
    before = container(service)
    if before is None:
        raise Failed("docker did not say which player container there is, so nothing was recreated")
    info["diagnostics"] = save_diagnostics(service, context)
    # Read again: the answer on the phone and the save both take their time.
    why_not = held_off(service)
    if why_not:
        raise Refused(why_not)
    done = service.system.run(recreate_argv(service), cwd=service.config["player_compose_dir"],
                              timeout=conf.PLAYER_WAIT)
    info["code"] = done.code
    why = "" if done.ok else f"; compose ended with code {done.code}: {last_line(service, done)}"
    # A container that dies on its way up still reads as running for a moment.
    service.system.sleep(service.config["health_gap"])
    after = container(service)
    if after is None:
        raise Failed("docker did not answer after the recreate, so it is not known whether the "
                     f"player was recreated{why}")
    if after["id"] is None:
        raise Failed(f"the player was not recreated: there is no player container now{why}")
    if after["id"] == before["id"]:
        raise Failed("the player was not recreated: it is the same container as before, and it is "
                     f"{after['state']}{why}")
    info["container"] = after["id"][:12]
    if after["state"] != "running":
        raise Failed(f"the player has a new container, but it is {after['state']}, not running{why}")
    answer = {"recreated": conf.PLAYER, "container": after["id"][:12],
              "replaced": (before["id"] or "")[:12] or None,
              "diagnostics": info["diagnostics"], "not_done": not_done(service)}
    if why:
        answer["warning"] = why.removeprefix("; ")
    return answer
