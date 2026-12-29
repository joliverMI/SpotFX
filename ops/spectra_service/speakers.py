"""The speaker server restarted, with every speaker as it was before.

snapserver does not save its settings on the way down, so it can come back
with every speaker at full volume, unmuted, and in a group of its own.  What
each one is set to is read first, and nothing is restarted when that cannot
be read.  Afterwards the settings are put back speaker by speaker as they
reconnect, and read once more: `restored` counts what was read back as
right, never what was sent.

The settings are kept in the run record before the restart, so they are still
there if this service stops half way.  Until all of them have read back right,
the run stays on file as open, and another restart is refused: it would read
the loud values and keep them as the ones from before.
"""
import json
import os

from .errors import Failed, Refused
from .records import new_run_id, stamp, write_json_whole

RPC = "http://127.0.0.1:1780/jsonrpc"

#: Seconds.  How long the speakers have to come back, and how often to look.
#: A volume is wrong for as long as nobody has looked, so it is looked often.
WAIT = 60
EVERY = 1


def rpc(service, method, **params):
    """The `result` of one call, or None.  snapserver sends its errors with
    HTTP 200, so the status alone proves nothing."""
    body = {"id": 1, "jsonrpc": "2.0", "method": method, **({"params": params} if params else {})}
    code, answer = service.system.http("POST", service.config.get("snapserver_rpc", RPC), body, timeout=5)
    return answer.get("result") if code == 200 and isinstance(answer, dict) else None


def read(service):
    """Every speaker and group, or None unless all of it could be read."""
    try:
        server = rpc(service, "Server.GetStatus")["server"]
        speakers, groups = {}, {}
        for group in server["groups"]:
            groups[group["id"]] = {"muted": bool(group["muted"]), "stream": group["stream_id"],
                                   "speakers": sorted(row["id"] for row in group["clients"])}
            for row in group["clients"]:
                volume = row["config"]["volume"]
                speakers[row["id"]] = {
                    "name": row["config"].get("name") or (row.get("host") or {}).get("name") or row["id"],
                    "connected": bool(row["connected"]), "percent": int(volume["percent"]),
                    "muted": bool(volume["muted"])}
    except (KeyError, TypeError, ValueError, AttributeError):
        return None
    return {"speakers": speakers, "groups": groups}


def group_of(state, speaker):
    return next((dict(group, id=name) for name, group in state["groups"].items()
                 if speaker in group["speakers"]), None)


def differences(was, now, heard):
    """{speaker id: what is not as it was}.  A speaker that was switched off
    before and is unknown now has nothing to put a setting on.

    `heard` are the speakers whose volume and mute have read back right once
    already.  From then on they are whoever turns them's own business, and
    are neither set again nor called wrong.
    """
    out = {}
    for speaker, held in was["speakers"].items():
        seen = now["speakers"].get(speaker)
        if seen is None or (held["connected"] and not seen["connected"]):
            if held["connected"]:
                out[speaker] = ["not back"]
            continue
        wrong = [what for what in ("percent", "muted") if speaker not in heard and seen[what] != held[what]]
        before, after = group_of(was, speaker), group_of(now, speaker)
        known = [name for name in before["speakers"] if name in now["speakers"]]
        if after["speakers"] != known:
            wrong.append("group")
        wrong += [f"group {what}" for what in ("muted", "stream") if after[what] != before[what]]
        if wrong:
            out[speaker] = wrong
    return out


def fix(service, was, now, heard):
    """One pass.  Volumes and mutes come first: they are what is heard."""
    for speaker, held in was["speakers"].items():
        seen = now["speakers"].get(speaker)
        if seen and speaker not in heard:
            rpc(service, "Client.SetVolume", id=speaker,
                volume={"percent": held["percent"], "muted": held["muted"]})
    for group in was["groups"].values():
        # Read again for each one: taking a speaker into a group splits
        # another, and gives what is left of it a new id.
        now = read(service)
        if now is None:
            return
        known = [name for name in group["speakers"] if name in now["speakers"]]
        if not known:
            continue
        holder = group_of(now, known[0])
        if holder["speakers"] != known:
            rpc(service, "Group.SetClients", id=holder["id"], clients=known)
        if holder["stream"] != group["stream"]:
            rpc(service, "Group.SetStream", id=holder["id"], stream_id=group["stream"])
        if holder["muted"] != group["muted"]:
            rpc(service, "Group.SetMute", id=holder["id"], mute=group["muted"])


def put_back(service, was):
    """Put the settings back until they read back right or the time is over.
    What is still not as it was, {speaker id: [what]}, and the speakers the
    server does not know any more."""
    ends = service.system.now() + WAIT
    left, unknown, heard = {speaker: ["not read"] for speaker in was["speakers"]}, [], set()
    while True:
        now = read(service)
        if now is not None:
            heard |= {speaker for speaker, held in was["speakers"].items()
                      if speaker in now["speakers"] and all(now["speakers"][speaker][what] == held[what]
                                                            for what in ("percent", "muted"))}
            left = differences(was, now, heard)
            unknown = [speaker for speaker in was["speakers"]
                       if speaker not in now["speakers"] and speaker not in left]
            if not left:
                return left, unknown
            fix(service, was, now, heard)
        if service.system.now() >= ends:
            return left, unknown
        service.system.sleep(EVERY)


CANNOT = ("the speaker server does not say what each speaker's volume, mute and group are, so they "
          "could not be put back and nothing was restarted")


def open_run(service):
    return os.path.join(service.config["state_dir"], "speakers-open-run.json")


def still_open(service, set_right):
    """Why the speakers may not be at settings worth keeping, or None.
    `set_right` is the run a caller says they have been set right after."""
    file_path = open_run(service)
    try:
        with open(file_path) as file:
            run = json.load(file)["run"]
        if not isinstance(run, str) or not run:
            raise ValueError("no run id")
    except FileNotFoundError:
        return None
    except (OSError, ValueError, KeyError, TypeError) as error:
        # No run can be named for it, so deleting it is the only way on.
        return (f"a restart is on file as not finished, and which run it was cannot be read ({type(error).__name__}), "
                "so what the speakers are at now may be too loud to keep, and nothing was restarted. Once the "
                f"speakers are right, delete `{file_path}` and ask again")
    if run == set_right:
        return None
    return (f"the restart of run {run} did not put every speaker back, so what they are at now may be too loud "
            "to keep, and nothing was restarted. Its record has the settings from before. Once the speakers are "
            f"right, ask again and name that run (`--run {run}`)")


def close_run(service, run):
    """Take the open run off file.  None, or what to say when it stays: the
    speakers are right by then, so it is no reason to call the restart failed."""
    try:
        os.remove(open_run(service))
    except FileNotFoundError:
        pass
    except OSError as error:
        return (f"every speaker this run restored is back, but `{open_run(service)}` could not be removed "
                f"({type(error).__name__}), "
                f"so the next restart is refused until it names this run (`--run {run}`) or the file is deleted")
    return None


def held_off(service, set_right=None):
    """Why the server is not restarted now, or None when it may be."""
    return still_open(service, set_right) or (CANNOT if read(service) is None else None)


def kept(was):
    """`was` for the run record, for a person to set by hand if it comes to
    that: by name, as a record hides an id that looks like a key and a
    group's id changes whenever its speakers do."""
    return [{"stream": group["stream"], "muted": group["muted"],
             "speakers": [{what: was["speakers"][speaker][what] for what in ("name", "percent", "muted")}
                          for speaker in group["speakers"]]}
            for group in was["groups"].values()]


def restart(service, context, info, set_right=None):
    why_not, was = still_open(service, set_right), read(service)
    if why_not or was is None:
        raise Refused(why_not or CANNOT)
    info["clients"] = len(was["speakers"])
    run = {"id": new_run_id(service.system.now()), "kind": "music snapserver-restart", "task": context.task,
           "user": context.user, "at": stamp(service.system.now()), "before": kept(was),
           "undo": {"action": "the settings under `before` are what was put back"}}
    service.records.save_run(run)
    write_json_whole(open_run(service), {"run": run["id"]})
    done = service.system.run(service.system.docker + ["restart", "snapserver"], timeout=300)
    info["code"] = done.code
    # Also after a restart that reported a failure: the server may be up
    # again all the same, and then its speakers are at whatever it remembers.
    left, unknown = put_back(service, was)
    stuck = None if left else close_run(service, run["id"])
    info["restored"] = len(was["speakers"]) - len(left) - len(unknown)
    wrong = "; ".join(f"{was['speakers'][speaker]['name']}: {', '.join(what)}" for speaker, what in left.items())
    if not done.ok:
        raise Failed(f"snapserver would not restart: {service.clean(done.err)[:200]}"
                     + (f". Not as before: {wrong}" if wrong else "") + f". Run {run['id']} has the settings"
                     + (f". Also, {stuck}" if stuck else ""))
    if left:
        raise Failed(f"snapserver was restarted, and these speakers are not as they were: {wrong}. "
                     f"Run {run['id']} has the settings from before")
    answer = {"restarted": "snapserver", "clients": len(was["speakers"]), "restored": info["restored"],
              "run": run["id"]}
    warnings = []
    if unknown:
        warnings.append("these speakers were off before, and the restarted server does not know them, so "
                        "they come back at its own settings and may be loud: "
                        + ", ".join(was["speakers"][speaker]["name"] for speaker in unknown))
    if stuck:
        warnings.append(stuck)
    if warnings:
        answer["warning"] = ". Also, ".join(warnings)
    return answer
