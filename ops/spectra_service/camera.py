"""The camera client's code, sent to the folder its unit runs from.

The client can be installed in two ways (`scripts/install_capture_client.sh`):
as a unit of the user's own service manager, or with `--system` as one of the
system's.  A copy sent to another folder, or a restart asked of the other
manager, changes nothing and can still answer 0, so both are asked first,
read-only, and what is running decides.  Anything unclear is refused before a
file is sent.
"""
import os
import shlex

from .errors import Failed, Refused

UNIT = "spectra-capture-client.service"
CODE = "spectra/capture_client"

#: How each manager is asked, and how it is told to restart.  Over ssh the
#: user's manager is found only through XDG_RUNTIME_DIR.  `-n`: a password
#: prompt nobody sees would hang until the timeout.
USER = "XDG_RUNTIME_DIR=/run/user/$(id -u) systemctl --user"
SCOPES = {"user": (USER, USER), "system": ("systemctl", "sudo -n systemctl")}

#: Seconds the restarted client has to stay up before it is believed.
SETTLE = 10


def remote(service, words, timeout=60):
    """One command on the camera computer.  BatchMode for the same reason as
    `-n` above."""
    return service.system.run(["ssh", "-o", "BatchMode=yes", service.config["kiosk_ssh"], words],
                              timeout=timeout)


def said(service, done):
    """The end of what a command complained of: ssh prints banners first."""
    return service.clean(done.err).strip()[-200:] or f"it answered {done.code}"


def status(service, scope):
    """{"LoadState", "ActiveState", "MainPID"} from this scope's manager, or
    {"unread": why} when it did not say."""
    done = remote(service, f"{SCOPES[scope][0]} show -p LoadState -p ActiveState -p MainPID {UNIT}")
    shown = dict(line.split("=", 1) for line in done.out.splitlines() if "=" in line)
    if done.ok and {"LoadState", "ActiveState", "MainPID"} <= set(shown):
        return shown
    return {"unread": said(service, done)}


def where(service):
    """{"scope", "pid", "folder"} of the client that is running."""
    seen = {scope: status(service, scope) for scope in SCOPES}
    unread = [f"{scope}: {shown['unread']}" for scope, shown in seen.items() if "unread" in shown]
    if unread:
        raise Refused(f"the camera computer does not say how the client runs ({'; '.join(unread)}), "
                      "so nothing is sent")
    running = [scope for scope, shown in seen.items()
               if shown["ActiveState"] == "active" and shown["MainPID"] not in ("", "0")]
    if len(running) != 1:
        states = ", ".join(f"{scope}: {shown['LoadState']} and {shown['ActiveState']}" for scope, shown in seen.items())
        raise Refused(("the camera client runs in both scopes" if running else "the camera client runs in no scope")
                      + f" ({states}), so where its code belongs is not clear and nothing is sent")
    scope, pid = running[0], seen[running[0]]["MainPID"]
    # Its launcher goes to the checkout before it starts python there with
    # `-m spectra.capture_client`, so that is the code it runs.
    folder = remote(service, f"readlink -e /proc/{int(pid)}/cwd").out.strip()
    code = os.path.join(folder, CODE)
    if not folder.startswith("/") or not remote(service, f"test -f {shlex.quote(code + '/__main__.py')}").ok:
        raise Refused("the folder the camera client runs from could not be read, or holds no client, "
                      "so nothing is sent")
    return {"scope": scope, "pid": pid, "folder": code}


def update(service, found, info):
    """Send, restart, and read back that a new client is running."""
    source = os.path.join(service.config["repo"], CODE) + "/"
    # `-c`: by default a file of the same size and second counts as sent, and
    # the old code would then be restarted as an update.
    # `-s`: the folder's name is taken as it is, whichever rsync is there.
    # Quoting it instead is right for an old one and wrong for a new one.
    sent = service.system.run(
        ["rsync", "-a", "-c", "-s", "--delete", "-e", "ssh -o BatchMode=yes", source,
         f"{service.config['kiosk_ssh']}:{found['folder']}/"], timeout=600)
    info["code"] = sent.code
    if not sent.ok:
        raise Failed("the camera client's code did not all arrive, and the old client was left running: "
                     + said(service, sent))
    done = remote(service, f"{SCOPES[found['scope']][1]} restart {UNIT}", timeout=300)
    info["restart_code"] = done.code
    if not done.ok:
        raise Failed("the new code is on the camera computer, but the client would not restart and is not "
                     f"running it: {said(service, done)}")
    pids = []
    for _ in range(2):
        service.system.sleep(SETTLE / 2)
        now = status(service, found["scope"])
        pids.append(now.get("MainPID") if now.get("ActiveState") == "active" else None)
    if None in pids or pids[0] != pids[1] or pids[0] == found["pid"]:
        raise Failed("the new code is on the camera computer and the restart was accepted, but no new "
                     "client stayed up")
    return {"kiosk": "updated", "scope": found["scope"], "folder": found["folder"]}
