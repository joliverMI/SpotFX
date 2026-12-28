"""Recreating the music player's container, and saying so only when it happened.

The runbook's step for a player that says playing without sound: save its
state, then recreate that one container.  `spotify-watchdog.service` does the
same on its own when it finds the fault; restarting that unit recreates
nothing, so this call never goes through it.

What the call answers is read back from docker, never taken from the exit
code of the command that was meant to do it.
"""
from . import config as conf
from .errors import Failed

NOT_DONE = ("the source is not selected and play is not pressed: do both from Home Assistant, "
            "and never press play while the player says Paused")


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
              "diagnostics": info["diagnostics"], "not_done": NOT_DONE}
    if why:
        answer["warning"] = why.removeprefix("; ")
    return answer
