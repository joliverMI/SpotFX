"""The menu: one function per verb, and the table that says what each needs.

Report section 3.2 is the menu this implements, minus `restart ledfx`: the
separate LedFX program is stopped and retired (report 7.2), so the service
has no verb that could start it.

Shape of every verb: it takes `(service, context, request)`, asks the
service for the gates it needs, performs at most one thing, and returns a
plain dict.  A verb that changes something writes a steps line through
`service.stepping` and, when it touches his physical room, the four
announcements through `service.records.announce`.

`--dry-run`: every live verb takes `dry_run: true` in its request and then
reports what it WOULD do, having done nothing.  The service's global
dry-run mode (`config["dry_run"]`) forces that on every verb at once, and
is how the tests exercise the whole menu.
"""
import json
import os
import re

from . import config as conf
from . import files_view, gates, player, switch
from .core import LIVE, READ, TAP
from .errors import Failed, Refused
from . import pages
from .records import new_run_id, stamp
from . import take

COMMIT = re.compile(r"\A[0-9a-f]{7,40}\Z")


# ---------------------------------------------------------------- read verbs

def status(service, context, request):
    """Everything a crewmate needs before it decides to ask for anything.

    The one verb that answers while crew access is off, because a crew that
    cannot read the switch cannot tell "off" from "broken".
    """
    access = service.crew_access()
    asleep = service.asleep()
    testing_open, testing_why = service.testing()
    units = {}
    for unit in conf.READ_UNITS:
        done = service.system.run(service.system.systemctl + [
            "show", "-p", "ActiveState", "-p", "SubState", "-p", "ActiveEnterTimestamp",
            f"{unit}.service"], timeout=30)
        shown = dict(line.split("=", 1) for line in done.out.splitlines() if "=" in line)
        units[unit] = {"active": shown.get("ActiveState", "unknown"),
                       "sub": shown.get("SubState", "unknown"),
                       "since": shown.get("ActiveEnterTimestamp", "")}
    head = service.system.run(service.system.git + ["rev-parse", "HEAD"],
                              cwd=service.config["repo"], timeout=60)
    origin = service.system.run(service.system.git + ["rev-parse", service.config["branch"]],
                                cwd=service.config["repo"], timeout=60)
    ownership, liveness = service.ownership(), service.liveness()
    return {
        "version": service.config.get("version", "not recorded"),
        "dry_run": service.dry,
        "crew_access": access or "unreadable",
        "crew_access_off_because": gates.crew_access_off_because(access),
        "sleeping": "unreadable" if asleep is None else ("on" if asleep else "off"),
        "testing": {"open": testing_open, "why": testing_why},
        "units": units,
        "head": head.out.strip() if head.ok else None,
        "origin": origin.out.strip() if origin.ok else None,
        "up_to_date": bool(head.ok and origin.ok and head.out.strip() == origin.out.strip()),
        "dist": dist_hashes(service),
        "ownership": service.clean(ownership) if ownership else None,
        "liveness": service.clean(liveness) if liveness else None,
        "two_writers": gates.two_writers(ownership, liveness),
        "busy": busy_because(service),
        "room_take": take.shown(service),
        "held_deploys": sorted(held_list(service)),
    }


def dist_hashes(service):
    """Which build of each page is being served, so "deployed" can be
    told from "merged": a frontend-only change needs no restart, and the
    only sign it landed is the dist folder changing."""
    return {page.name: pages.served(service, page) for page in pages.PAGES}


def held_list(service):
    return gates.held_deploys(service.config["repo"], service.config["held_deploys"])


def busy_because(service):
    """A plain reason the live system is busy, or None.

    A night run or a capture is the house doing something on its own; a
    restart in the middle of either is a visible failure in his room, so
    every live verb checks this.
    """
    reasons = []
    path = os.path.join(service.config["repo"], "storage/spectra/night_runs.json")
    try:
        nights = json.loads(gates.read_plain(path, 4_000_000)).get("nights") or []
        if any(isinstance(night, dict) and night.get("state") == "running" for night in nights):
            reasons.append("a night run is running")
    except (OSError, UnicodeDecodeError, ValueError, AttributeError):
        pass
    status_code, body = service.system.http(
        "GET", service.config["spectra_url"] + "/api/rooms/capture-queue")
    if status_code == 200 and isinstance(body, dict) and body.get("running"):
        reasons.append("a room capture is running")
    return "; ".join(reasons) or None


def require_restart_safe(service, units, verb="restarted"):
    """The gate `restart`, `deploy` and `rollback` all share: report 3.2
    gives `deploy` and `rollback` the same gates as `restart`, so the busy
    refusal and the spotfx-while-Spectra-owns-the-room refusal live here
    once rather than three times at risk of drifting apart.
    """
    busy = busy_because(service)
    if busy:
        raise Refused(f"{busy}, so nothing is {verb} until it finishes")
    owner = gates.room_owner(service.ownership()) if "spotfx" in units else None
    if owner == "engine":
        raise Refused(
            "refused: the new engine holds the room, and spot-effects runs the only reverse proxy "
            "onto /spectra/* — restarting it makes every port-8000 address unreachable. Ask him to "
            "do it, or switch back to Disco Lights and release the room first.")
    if owner == "spectra":
        raise Refused(
            "refused: Disco Lights owns the room, and spot-effects runs the only reverse proxy onto "
            "/spectra/* — restarting it makes every port-8000 address unreachable and drops the "
            "live music bridge Disco Lights' engine reads. Ask him to do it, or release the room first.")


def logs(service, context, request):
    unit = str(request.get("unit") or "")
    if unit not in conf.READ_UNITS:
        raise Refused(f"logs reads {', '.join(conf.READ_UNITS)}")
    try:
        lines = int(request.get("lines", 200))
    except (TypeError, ValueError):
        raise Refused("lines is a number") from None
    lines = max(1, min(2000, lines))
    done = service.system.run(service.system.journalctl + [
        "-u", f"{unit}.service", "-n", str(lines), "--no-pager", "--output", "short-iso"],
        timeout=120)
    if not done.ok and not done.out:
        raise Failed(f"the journal could not be read: {service.clean(done.err)[:200]}")
    return {"unit": unit, "lines": lines, "text": service.clean(done.out)}


def health(service, context, request):
    """The post-deploy read-back, and the same check on demand.

    Liveness twice, `health_gap` seconds apart, so a plane that is alive now
    and wedged in ten seconds is not reported healthy; every device's own
    online flag and the activation gaps alongside, because a config-declared
    virtual that never came up is a silent failure the liveness word alone
    does not show.

    Every fixture is sampled THROUGH SPECTRA'S OWN API, never by talking to
    a WLED or to the Hue bridge: the service holds no device credential and
    is not going to start.
    """
    first = service.liveness()
    service.system.sleep(service.config["health_gap"])
    second = service.liveness()
    status_code, devices = service.system.http(
        "GET", service.config["spectra_url"] + "/api/devices")
    gaps = (second or {}).get("activation_gaps") or {}
    stale = sorted(name for name, value in ((second or {}).get("virtuals") or {}).items()
                   if isinstance(value, dict) and value.get("active") and not value.get("fresh"))
    offline = sorted(name for name, value in ((second or {}).get("devices") or {}).items()
                     if isinstance(value, dict) and not value.get("online"))
    healthy = bool(first and second
                   and first.get("state") == second.get("state")
                   and second.get("healthy") is True
                   and not gaps and not stale)
    return {"healthy": healthy,
            "first": service.clean(first), "second": service.clean(second),
            "gap_seconds": service.config["health_gap"],
            "activation_gaps": service.clean(gaps),
            "stale_virtuals": stale, "offline_devices": offline,
            "devices": service.clean(devices) if status_code == 200 else None,
            "ownership": service.clean(service.ownership())}


def files(service, context, request):
    what = str(request.get("do") or "list")
    if what == "list":
        return files_view.listing(service, request.get("under"))
    if what == "show":
        return files_view.show(service, request.get("name"))
    if what == "find":
        return files_view.find(service, request.get("find"), request.get("under"))
    raise Refused("files takes list, show or find")


def house_plan_read(service, context, request):
    """The house plan view's waiting changes, for House to carry onto the house
    map: the House crew cannot reach SPECTRA's own API port."""
    status_code, body = service.system.http(
        "GET", service.config["spectra_url"] + "/api/house-plan")
    if status_code != 200 or not isinstance(body, dict):
        raise Failed(f"Disco Lights did not answer with the house plan (status {status_code})")
    return service.clean(body)


def runs(service, context, request):
    """The run records, so a rollback can be asked for by name."""
    if request.get("run"):
        return {"run": service.clean(service.records.load_run(str(request["run"])))}
    return {"runs": service.records.list_runs()}


# ---------------------------------------------------------------- live verbs

def restart(service, context, request):
    target = str(request.get("target") or "")
    if target not in conf.RESTARTABLE:
        raise Refused(f"restart takes {' or '.join(conf.RESTARTABLE)}"
                      " (there is no restart ledfx: that program is retired)")
    require_restart_safe(service, [target])
    service.authorize(context, LIVE, f"restart {target}",
                      f"restart the {target} service")
    return perform_restart(service, context, [target], f"restart {target}",
                           f"the {target} service is restarted")


def perform_restart(service, context, units, step, words):
    """One restart of these units with the four announcements and a read-back.

    A restart of `spectra` re-activates the live room if SPECTRA owns it, so
    it is an action in his physical room every time and is announced as one,
    never as a quiet operation.
    """
    plan = {"units": list(units), "command": service.system.systemctl + ["restart", *units]}
    if context.dry:
        return {"dry_run": True, "would": plan, "announcements": ["BEFORE", "START", "END"]}
    with service.only_one():
        service.records.announce(context, "BEFORE", f"{words}; {what_the_room_sees(units)}")
        with service.stepping(context, step, units=units) as info:
            service.records.announce(context, "START", f"{step} has begun")
            done = service.system.run(service.system.systemctl + ["restart", *units],
                                      timeout=service.config["restart_wait"])
            info["code"] = done.code
            if not done.ok:
                service.records.announce(context, "END", f"{step} FAILED: {service.clean(done.err)[:160]}")
                raise Failed(f"the restart failed: {service.clean(done.err)[:200]}")
            back = health(service, context, {})
            info["healthy"] = back["healthy"]
            service.records.announce(
                context, "END", f"{step} finished; health {'good' if back['healthy'] else 'NOT good'}")
    return {"restarted": list(units), "health": back}


def what_the_room_sees(units):
    """The seconds are measured ones: six restarts of spectra took 9 to 35."""
    if "spectra" in units:
        return "about 9-35 s, the room may go dark and come back"
    return ("the room may go dark and come back" if set(units) - set(conf.DRIVE_NOTHING)
            else "the lights are not touched")


def deploy(service, context, request):
    commit = str(request.get("commit") or "").strip()
    if not COMMIT.fullmatch(commit):
        raise Refused("name the commit as a hex sha")
    service.system.run(service.system.git + ["fetch", "--quiet", "origin"],
                       cwd=service.config["repo"], timeout=300)
    on_branch = service.system.run(
        service.system.git + ["merge-base", "--is-ancestor", commit, service.config["branch"]],
        cwd=service.config["repo"], timeout=120)
    if not on_branch.ok:
        raise Refused(f"{commit} is not on {service.config['branch']}, so it is not deployed")
    held = held_because(service, commit, request.get("pr"))
    if held:
        raise Refused(f"{commit} is on his held-deploy list — {held}")
    before = service.system.run(service.system.git + ["rev-parse", "HEAD"],
                                cwd=service.config["repo"], timeout=60)
    if not before.ok:
        raise Failed("the live checkout's HEAD cannot be read")
    units = units_for(service, before.out.strip(), commit)
    require_restart_safe(service, units, "deployed")
    service.authorize(context, LIVE, f"deploy {commit}",
                      f"deploy {commit[:12]} and restart {', '.join(units) or 'nothing'}")
    moved_pages = pages.touched(pages.changed_files(service, before.out.strip(), commit))
    plan = {"commit": commit, "from": before.out.strip(), "units": units,
            "pages": [page.name for page in moved_pages]}
    if context.dry:
        return {"dry_run": True, "would": plan}
    run = {"id": new_run_id(service.system.now()), "kind": "deploy", "task": context.task,
           "user": context.user, "at": stamp(service.system.now()), "commit": commit,
           "previous_head": before.out.strip(), "units": units,
           "undo": {"action": "rollback", "run": None}}
    with service.only_one():
        snapshot = service.snapshot(context, f"before deploy {commit}")
        run["snapshot"] = snapshot
        with service.stepping(context, f"deploy {commit}", units=units) as info:
            service.records.announce(context, "BEFORE",
                                     f"deploying {commit[:12]}; {', '.join(units) or 'no unit'} restarts, "
                                     f"{what_the_room_sees(units)}")
            moved = service.system.run(service.system.git + ["merge", "--ff-only", commit],
                                       cwd=service.config["repo"], timeout=300)
            if not moved.ok:
                raise Failed(f"the live checkout would not fast-forward: {service.clean(moved.err)[:200]}")
            run["built"] = build(service, context, before.out.strip(), commit)
            # The copies a rollback of this run restores.
            run["pages"] = run["built"].pop("pages")
            if not run["built"]["ok"]:
                # Back to where it was, BEFORE anything restarts: a web build
                # that fails must stop the deploy, not half-apply it.  The
                # pages too: a build empties its folder before it fills it.
                service.system.run(service.system.git + ["reset", "--hard", before.out.strip()],
                                   cwd=service.config["repo"], timeout=300)
                served = pages.undo_builds(service, run["pages"])
                raise Failed(f"a build failed, so nothing was restarted: {run['built']['why']}"
                             + (f". {served}" if served else ""))
            # Written before the restart, and again with its outcome: a
            # restart that fails is when this run most needs rolling back.
            run["undo"]["run"] = run["id"]
            service.records.save_run(run)
            service.records.announce(context, "START", f"deploy {commit[:12]} has begun")
            if units:
                done = service.system.run(service.system.systemctl + ["restart", *units],
                                          timeout=service.config["restart_wait"])
                info["code"] = done.code
                if not done.ok:
                    service.records.announce(context, "END", f"deploy {commit[:12]} FAILED to restart")
                    raise Failed(f"the restart failed: {service.clean(done.err)[:200]}. "
                                 f"`rollback {run['id']}` undoes this deploy")
            back = health(service, context, {})
            info["healthy"] = back["healthy"]
            run["health"] = back["healthy"]
            cleared = info["cleared"] = pages.prune(service, run)
            service.records.announce(
                context, "END",
                f"deploy {commit[:12]} finished; health {'good' if back['healthy'] else 'NOT good'}")
        service.records.save_run(run)
    return {"deployed": commit, "units": units, "run": run["id"], "pages": run["pages"],
            "cleared": cleared, "snapshot": snapshot.get("snapshot"), "health": back}


#: Which units run which code, taken from what each one's entry point imports,
#: imports inside functions too.  SpotFX imports two of the scripts, and both
#: `key.py` files.  All four units run from one environment, and a deploy
#: installs `requirements.txt` into it and no other list.
#: Left out: `config.py` for spectra, which `fx/facade.py` reads only when no
#: host was handed to it.  Spectra hands it one while it holds the room; after
#: a release it may read that file, as it was when spectra started.
REQUIREMENTS = "requirements.txt"
RUNS = (
    (r"spectra/", ("spectra",)),
    (r"fx/", ("spectra", "spotfx", "spotfx-capture-lane")),
    (r"(main|config)\.py$|(api|routers|services|models|bench)/|scripts/(tune|score)_triggers\.py$",
     ("spotfx", "spotfx-capture-lane")),
    (r"capture_lane/", ("spotfx-capture-lane",)),
    (r"capture_lane/key\.py$", ("spotfx",)),
    (r"jukebox_guest/", ("spotfx-jukebox-guest",)),
    (r"jukebox_guest/key\.py$", ("spotfx", "spotfx-capture-lane")),
    (re.escape(REQUIREMENTS) + "$", conf.RESTARTABLE),
)


def units_for(service, before, commit):
    """Which units a deploy restarts: every one that runs code that changed.
    A frontend-only change restarts nothing — it is a rebuild and a refresh.
    """
    done = service.system.run(service.system.git + ["diff", "--name-only", f"{before}..{commit}"],
                              cwd=service.config["repo"], timeout=120)
    if not done.ok:
        raise Failed(f"git did not say what changed, so nothing was: {service.clean(done.err)[:200]}")
    changed = [name for name in done.out.splitlines() if name and not name.startswith("spectra/web/")]
    moved = {unit for path, units in RUNS if any(re.match(path, name) for name in changed) for unit in units}
    return [unit for unit in conf.RESTARTABLE if unit in moved]


def build(service, context, before, commit):
    """pip when the requirements moved, and each page whose source did, its
    built folder copied first (`pages.py`).

    A build runs BEFORE any restart, and its failure stops the deploy: a
    half-built dist served to his browser is worse than a deploy that did
    not happen.
    """
    done = service.system.run(service.system.git + ["diff", "--name-only", f"{before}..{commit}"],
                              cwd=service.config["repo"], timeout=120)
    changed = [name for name in done.out.splitlines() if name]
    steps_done, failures, built_pages = [], [], []
    repo = service.config["repo"]
    if REQUIREMENTS in changed:
        pip = service.system.run([os.path.join(repo, ".venv/bin/pip"), "install", "-r",
                                  REQUIREMENTS], cwd=repo, timeout=1800)
        steps_done.append("pip")
        if not pip.ok:
            failures.append(f"pip: {service.clean(pip.err)[:200]}")
    installed = set()
    for page in pages.touched(changed):
        row = pages.build(service, page, installed)
        steps_done.append(f"{page.name} page")
        built_pages.append({name: row[name] for name in ("page", "copy", "before", "after")})
        if not row["ok"]:
            failures.append(f"the {page.name} page: {row['why']}")
    return {"ok": not failures, "steps": steps_done, "why": "; ".join(failures),
            "pages": built_pages}


def held_because(service, commit, pr=None):
    return gates.held_because(held_list(service), commit, pr)


def rollback(service, context, request):
    run = service.records.load_run(str(request.get("run") or ""))
    previous = run.get("previous_head")
    if not previous or not COMMIT.fullmatch(previous):
        raise Refused(f"run {run.get('id')} does not record a previous HEAD to go back to")
    # `run.get("units")` on purpose, not `or`: a frontend-only deploy records
    # `"units": []` meaning "restarted nothing", and `or` would read that
    # empty-but-present list the same as a missing key and restart both units.
    units = run.get("units") if run.get("units") is not None else list(conf.RESTARTABLE)
    # The record is a file: a name in it that is retired by now, or was put
    # there by hand, is not one to start.
    units = [unit for unit in units if unit in conf.RESTARTABLE]
    # And whatever else goes back with the checkout: a deploy made after this
    # run is undone too, and its unit would go on running code that is gone.
    units += [unit for unit in units_for(service, previous, "HEAD") if unit not in units]
    require_restart_safe(service, units, "rolled back")
    way_back = pages.way_back(service, run, previous)
    service.authorize(context, LIVE, f"rollback {run['id']}",
                      f"roll back to {previous[:12]} and restart {', '.join(units) or 'nothing'}")
    if context.dry:
        return {"dry_run": True, "would": {
            "checkout": previous, "units": units,
            "pages": {page.name: f"restore {made}" if made else "rebuild: there is no copy"
                      for page, made in way_back}}}
    with service.only_one():
        with service.stepping(context, f"rollback {run['id']}", units=units) as info:
            service.records.announce(context, "BEFORE",
                                     f"rolling back to {previous[:12]}; "
                                     f"{', '.join(units) or 'no unit'} restarts")
            back_out = service.system.run(service.system.git + ["reset", "--hard", previous],
                                          cwd=service.config["repo"], timeout=300)
            if not back_out.ok:
                raise Failed(f"the checkout would not go back: {service.clean(back_out.err)[:200]}")
            service.records.announce(context, "START", f"rollback to {previous[:12]} has begun")
            served = pages.go_back(service, way_back, previous)
            cleared = info["cleared"] = pages.prune(service, run)
            info["pages"] = {name: row["did"] for name, row in served.items()}
            # As deploy does: a rollback that restarts nothing (the deploy it
            # undoes was frontend-only) skips the restart call entirely
            # rather than running `systemctl restart` with no unit named.
            if units:
                done = service.system.run(service.system.systemctl + ["restart", *units],
                                          timeout=service.config["restart_wait"])
                info["code"] = done.code
                if not done.ok:
                    service.records.announce(context, "END", "rollback FAILED to restart")
                    raise Failed(f"the restart failed: {service.clean(done.err)[:200]}")
            back = health(service, context, {})
            info["healthy"] = back["healthy"]
            service.records.announce(
                context, "END",
                "; ".join(filter(None, (
                    f"rollback to {previous[:12]} finished", pages.said(served),
                    f"health {'good' if back['healthy'] else 'NOT good'}"))))
    stuck = [f"the {name} page is NOT back: {row['why']}"
             for name, row in served.items() if row["did"] == "nothing"]
    if stuck:
        raise Failed(f"the code is back at {previous[:12]} and {', '.join(units) or 'nothing'} was "
                     f"restarted, health {'good' if back['healthy'] else 'NOT good'}, but "
                     + "; ".join(stuck))
    return {"rolled_back_to": previous, "units": units, "pages": served, "cleared": cleared, "health": back}


def room(service, context, request):
    """`take room <reason> <max minutes>` and `release room`.

    The one verb that deliberately changes his physical room, so it carries
    all four announcements: BEFORE and START around the take, END when the
    take lands, and RELEASE the instant the room is his again.  The deadline
    a take names is written down before it is asked for and kept by `take.py`,
    whether or not anybody comes back to release it.
    """
    what = str(request.get("do") or "")
    if what not in ("take", "release"):
        raise Refused("room takes take or release")
    ownership, liveness = service.ownership(), service.liveness()
    gates.require_room_safe(ownership, liveness)
    # Refused here, before anything is announced or anyone is asked: the app
    # would refuse the request anyway.
    if gates.room_owner(ownership) == "engine":
        raise Refused(f"the new engine holds the room, so there is nothing to {what} here until "
                      "it is switched back to Disco Lights")
    if what == "release":
        service.authorize(context, LIVE, "release room", "give the room back")
        if context.dry:
            return {"dry_run": True, "would": {"post": "/api/ownership/release"}}
        with service.only_one(), service.stepping(context, "release room") as info:
            released, unconfirmed, info["code"], body = take.give_back(service, "spectra service")
            if not released:
                raise Failed(f"the release was refused: {service.clean(body)}")
            service.records.announce(context, "RELEASE", "the room is back under its own owners"
                                     + take.unconfirmed_words(unconfirmed))
        return {"released": True, "verified": unconfirmed is None, "answer": service.clean(body)}

    reason = str(request.get("reason") or "").strip()
    try:
        minutes = int(request.get("minutes") or 0)
    except (TypeError, ValueError):
        raise Refused("minutes is a number") from None
    if not reason:
        raise Refused("say why the room is being taken")
    if not 1 <= minutes <= 120:
        raise Refused("a take names its own deadline, 1 to 120 minutes")
    # The night rule: a take that would light a dark room between 22:30 and
    # 08:30 is refused outright, whoever asks and whatever the switch says.
    if gates.room_owner(ownership) != "spectra":
        gates.require_not_night(service.system.localtime(), "taking the room")
    if request.get("audio"):
        gates.require_awake(service.asleep(), "a take that makes a sound")
    service.authorize(context, LIVE, f"take room for {minutes} minutes",
                      f"take the room for {minutes} minutes: {reason}")
    if context.dry:
        return {"dry_run": True, "would": {"post": "/api/ownership/handover", "to": "spectra",
                                          "minutes": minutes, "reason": reason}}
    with service.only_one():
        attempt = take.arm(service, context, reason, minutes)
        service.records.announce(
            context, "BEFORE",
            f"taking the room for up to {minutes} min: {reason}. Lights change; released {minutes} "
            f"min after the take lands, about {stamp(service.system.now() + minutes * 60)}, later only "
            "while a run is active")
        with service.stepping(context, f"take room {minutes}m", deadline_minutes=minutes) as info:
            service.records.announce(context, "START", "the take has begun")
            with take.asking(service):
                try:
                    take.posting(service, attempt)
                except Failed as error:
                    service.records.announce(context, "END", f"the take FAILED: {error}")
                    raise
                code, body = service.system.http(
                    "POST", service.app_url("spectra") + "/api/ownership/handover",
                    {"to": "spectra", "reason": f"spectra service: {reason}", "wait": True},
                    timeout=service.config["restart_wait"])
                until = take.settle(service, attempt, code)
            info["code"] = code
            if until is None and 400 <= code < 500:
                service.records.announce(context, "END", f"the take FAILED: {service.clean(body)}")
                raise Failed(f"the take was refused: {service.clean(body)}")
            if until is None:
                words = (f"the take FAILED (status {code}: {service.clean(body)}) and the ownership record "
                         "does not show it. If the room is held after all, nothing here releases it")
                service.records.announce(context, "END", words)
                raise Failed(words)
            if code not in (200, 202):
                words = (f"the take was not confirmed (status {code}: {service.clean(body)}), and the "
                         f"room may be held; if it is, it is released at {stamp(until)}")
                service.records.announce(context, "END", words)
                raise Failed(words)
            service.records.announce(
                context, "END",
                f"the room is held until {stamp(until)}; `room release` gives it back sooner")
        run = {"id": new_run_id(service.system.now()), "kind": "take room", "task": context.task,
               "user": context.user, "at": stamp(service.system.now()), "minutes": minutes,
               "reason": reason, "deadline": stamp(until),
               "undo": {"action": "room", "do": "release"}}
        service.records.save_run(run)
    return {"taken": True, "minutes": minutes, "run": run["id"],
            "deadline": run["deadline"], "answer": service.clean(body)}


def api(service, context, request):
    """A proxied call to Spectra on 8010 or SpotFX on 8000.

    Every GET passes.  A write passes only when its path is on
    `config.API_WRITE_ALLOWED`, takes a storage snapshot first and leaves a
    run record with the snapshot to undo from.  Anything that drives light
    directly is refused here whatever the method: the room has its own verb,
    and a take announces itself.
    """
    app = str(request.get("app") or "spectra")
    method = str(request.get("method") or "GET").upper()
    path = str(request.get("path") or "")
    if not path.startswith("/api/"):
        raise Refused("the path starts with /api/")
    if ".." in path:
        raise Refused("that path is not allowed")
    if any(path.startswith(name) for name in conf.API_REFUSED):
        raise Refused(f"{path} drives the room or the world directly and is refused here; "
                      "use `room take` for the room")
    if method == "GET":
        code, body = service.system.http("GET", service.app_url(app) + path)
        return {"status": code, "body": service.clean(body)}
    if method not in ("POST", "PUT", "PATCH", "DELETE"):
        raise Refused("api takes GET, POST, PUT, PATCH or DELETE")
    if not any(path.startswith(name) for name in conf.API_WRITE_ALLOWED):
        raise Refused(f"{method} {path} is not on the write allow-list")
    service.authorize(context, LIVE, f"{method} {path}", f"{method} {path} on {app}")
    if context.dry:
        return {"dry_run": True, "would": {"app": app, "method": method, "path": path}}
    with service.only_one():
        snapshot = service.snapshot(context, f"before {method} {path}")
        code, body = service.system.http(method, service.app_url(app) + path, request.get("body"))
        run = {"id": new_run_id(service.system.now()), "kind": "api", "task": context.task,
               "user": context.user, "at": stamp(service.system.now()), "app": app,
               "method": method, "path": path, "status": code, "snapshot": snapshot,
               "undo": {"action": "restore the snapshot", "snapshot": snapshot.get("snapshot")}}
        service.records.save_run(run)
        after = service.diff(snapshot["snapshot"]) if snapshot.get("snapshot") else None
    return {"status": code, "body": service.clean(body), "run": run["id"],
            "snapshot": snapshot.get("snapshot"), "diff": after}


def storage(service, context, request):
    what = str(request.get("do") or "")
    if what == "snapshot":
        return service.snapshot(context, str(request.get("note") or ""))
    if what == "diff":
        if not request.get("snapshot"):
            raise Refused("name the snapshot to compare")
        return service.diff(str(request["snapshot"]),
                            str(request["against"]) if request.get("against") else None)
    raise Refused("storage takes snapshot or diff")


def script(service, context, request):
    """One of an allow-listed set of repository migration scripts.

    Dry-run by default in its own right: without `apply` the script is run
    with no `--apply`, which every one of these scripts treats as "say what
    you would change".  `apply` additionally needs his tap and takes a
    storage snapshot first.
    """
    name = str(request.get("name") or "")
    if name not in conf.SCRIPTS:
        raise Refused(f"script runs one of: {', '.join(conf.SCRIPTS)}")
    apply = bool(request.get("apply"))
    argv = [os.path.join(service.config["repo"], ".venv/bin/python"),
            os.path.join("scripts", name)] + (["--apply"] if apply else [])
    service.authorize(context, TAP if apply else LIVE, f"script {name}{' --apply' if apply else ''}",
                      f"run scripts/{name}{' and APPLY its changes' if apply else ' as a dry run'}")
    if context.dry:
        return {"dry_run": True, "would": {"script": name, "apply": apply, "argv": argv}}
    with service.only_one():
        snapshot = service.snapshot(context, f"before script {name}") if apply else None
        with service.stepping(context, f"script {name}", apply=apply) as info:
            done = service.system.run(argv, cwd=service.config["repo"],
                                      timeout=service.config["script_timeout"])
            info["code"] = done.code
        run = {"id": new_run_id(service.system.now()), "kind": "script", "task": context.task,
               "user": context.user, "at": stamp(service.system.now()), "script": name,
               "apply": apply, "code": done.code, "snapshot": snapshot,
               "undo": ({"action": "restore the snapshot", "snapshot": snapshot["snapshot"]}
                        if snapshot else {"action": "nothing was changed"})}
        service.records.save_run(run)
    return {"script": name, "apply": apply, "code": done.code,
            "out": service.clean(done.out)[-20000:], "err": service.clean(done.err)[-4000:],
            "run": run["id"], "snapshot": (snapshot or {}).get("snapshot")}


def music(service, context, request):
    """The two music actions, both of them his tap every time.

    `snapserver-restart` saves every client's volume, mute and group before
    the container goes down and puts them back after, because a snapserver
    that comes back with everything at 100 is a genuinely unpleasant
    surprise in a quiet house.  `spotify-recreate` is `player.recreate`.
    Order 27 holds: neither runs while he sleeps.
    """
    what = str(request.get("do") or "")
    if what not in ("snapserver-restart", "spotify-recreate"):
        raise Refused("music takes snapserver-restart or spotify-recreate")
    gates.require_awake(service.asleep(), f"music {what}")
    gates.require_access(service.crew_access())
    # Refused before his phone is asked; `player.recreate` looks again after it.
    why_not = player.held_off(service) if what == "spotify-recreate" else None
    if why_not and not (context.dry or service.dry):
        raise Refused(why_not)
    service.authorize(context, TAP, f"music {what}",
                      "restart snapserver, putting every client's volume back"
                      if what == "snapserver-restart" else "recreate the Spotify container")
    if context.dry:
        would = {"music": what}
        if why_not:
            would = {"refuse": why_not}
        elif what == "spotify-recreate":
            would["argv"] = player.recreate_argv(service)
        return {"dry_run": True, "would": would}
    with service.only_one(), service.stepping(context, f"music {what}") as info:
        if what == "snapserver-restart":
            saved = snap_clients(service)
            info["clients"] = len(saved)
            done = service.system.run(service.system.docker + ["restart", "snapserver"], timeout=300)
            info["code"] = done.code
            if not done.ok:
                raise Failed(f"snapserver would not restart: {service.clean(done.err)[:200]}")
            service.system.sleep(service.config["health_gap"])
            info["restored"] = restore_snap_clients(service, saved)
            return {"restarted": "snapserver", "clients": len(saved), "restored": info["restored"]}
        return player.recreate(service, context, info)


def snap_clients(service):
    """Every snapserver client's volume, mute and group, through its own RPC."""
    code, body = service.system.http(
        "POST", service.config.get("snapserver_rpc", "http://127.0.0.1:1780/jsonrpc"),
        {"id": 1, "jsonrpc": "2.0", "method": "Server.GetStatus"})
    if code != 200 or not isinstance(body, dict):
        return []
    saved = []
    for group in (((body.get("result") or {}).get("server") or {}).get("groups") or []):
        for client in group.get("clients") or []:
            volume = (client.get("config") or {}).get("volume") or {}
            saved.append({"id": client.get("id"), "group": group.get("id"),
                          "percent": volume.get("percent"), "muted": volume.get("muted")})
    return saved


def restore_snap_clients(service, saved):
    put_back = 0
    for client in saved:
        if client.get("id") is None or client.get("percent") is None:
            continue
        code, _ = service.system.http(
            "POST", service.config.get("snapserver_rpc", "http://127.0.0.1:1780/jsonrpc"),
            {"id": 1, "jsonrpc": "2.0", "method": "Client.SetVolume",
             "params": {"id": client["id"],
                        "volume": {"percent": client["percent"], "muted": bool(client.get("muted"))}}})
        put_back += int(code == 200)
    return put_back


def kiosk(service, context, request):
    """Send the deployed capture client to the kiosk and restart its unit."""
    if str(request.get("do") or "") != "update-client":
        raise Refused("kiosk takes update-client")
    host = service.config.get("kiosk_ssh")
    if not host:
        raise Refused("the service does not know the kiosk, so nothing is sent")
    service.authorize(context, TAP, "kiosk update-client",
                      "send the deployed capture client to the kiosk and restart it")
    source = os.path.join(service.config["repo"], "spectra/capture_client") + "/"
    if context.dry:
        return {"dry_run": True, "would": {"rsync": source, "to": host}}
    with service.only_one(), service.stepping(context, "kiosk update-client") as info:
        sent = service.system.run(["rsync", "-a", "--delete", source,
                                   f"{host}:spectra-capture-client/"], timeout=600)
        info["code"] = sent.code
        if not sent.ok:
            raise Failed(f"the kiosk could not be reached: {service.clean(sent.err)[:200]}")
        restarted = service.system.run(
            ["ssh", host, "systemctl", "--user", "restart", "spectra-capture-client"], timeout=300)
        info["restart_code"] = restarted.code
        if not restarted.ok:
            raise Failed(f"the kiosk client would not restart: {service.clean(restarted.err)[:200]}")
    return {"kiosk": "updated"}


def hold(service, context, request):
    """His held-deploy list.  His tap only, always: the list is his.

    The list is the one thing in the service that says "not this one, not
    yet" about his own repository, so no testing switch and no panel
    approval reaches it — only the phone.
    """
    what = str(request.get("do") or "")
    if what not in ("deploy", "release"):
        raise Refused("hold takes deploy or release")
    key = str(request.get("pr") or request.get("commit") or "").strip()
    if not key:
        raise Refused("name the pull request or the commit")
    reason = str(request.get("reason") or "").strip()
    if what == "deploy" and not reason:
        raise Refused("say why it is held")
    service.authorize(context, TAP, f"hold {what} {key}",
                      f"hold {key} back from deploys: {reason}" if what == "deploy"
                      else f"let {key} be deployed again")
    path = os.path.join(service.config["repo"], service.config["held_deploys"])
    if context.dry:
        held = held_list(service)
        if what == "deploy":
            held[key] = reason
        elif key not in held:
            raise Refused(f"{key} is not on the held-deploy list")
        else:
            held.pop(key)
        return {"dry_run": True, "would": {"held_deploys": sorted(held)}}
    # Read, mutate and write his held-deploy list under the same lock every
    # other TAP-level write takes, so two holds landing close together
    # cannot race and silently drop one's change to his own list.
    with service.only_one():
        held = held_list(service)
        if what == "deploy":
            held[key] = reason
        else:
            if key not in held:
                raise Refused(f"{key} is not on the held-deploy list")
            held.pop(key)
        from .records import write_json_whole
        write_json_whole(path, held, mode=0o644)
        service.records.step(context, f"hold {what} {key}", service.system.now(), service.system.now(),
                             None, held=sorted(held))
    return {"held_deploys": held}


# ---------------------------------------------------------------- the table

#: Verb name -> (function, level).  `status` is READ so it answers while the
#: master switch is off; every other verb's level is the gate it declares.
MENU = {
    "status": (status, READ),
    "logs": (logs, READ),
    "health": (health, READ),
    "files": (files, READ),
    "runs": (runs, READ),
    "house_plan_read": (house_plan_read, READ),
    "restart": (restart, LIVE),
    "deploy": (deploy, LIVE),
    "rollback": (rollback, LIVE),
    "room": (room, LIVE),
    "api": (api, LIVE),
    "storage": (storage, READ),
    "script": (script, LIVE),
    "music": (music, TAP),
    "kiosk": (kiosk, TAP),
    "hold": (hold, TAP),
    "switch_state": (switch.switch_state, READ),
    "switch_export": (switch.switch_export, READ),
    "stand_down": (switch.stand_down, LIVE),
    "come_back": (switch.come_back, LIVE),
}


def handle(service, context, action, request):
    """Run one verb.  Everything that is not a verb is refused by name."""
    from . import emergency
    if action == "emergency":
        return emergency.handle(service, context, request)
    if action not in MENU:
        known = ", ".join(sorted(list(MENU) + ["emergency"]))
        raise Refused(f"there is no {action} verb; the menu is: {known}")
    verb, _level = MENU[action]
    # THE READ VERBS ANSWER WHILE THE MASTER SWITCH IS OFF, on purpose, and
    # this is the one place the design's two sentences about the switch have
    # to be reconciled.  Report 3.1 says "off = the service does nothing but
    # answer status"; report 3.2's gates column says `status`, `logs`,
    # `health` and `files` need NO gate; and the phase 1 exit criterion
    # (report section 5) is literally "status, logs, health, files answered
    # to the infinitary account from a test call" with crew access OFF.  So
    # the switch governs every CHANGE and nothing that only reads: a crew
    # that cannot read the journal cannot tell a switch that is off from a
    # service that is broken, which is exactly the state phase 1 installs.
    # The gate lives in `Service.authorize`, which every live verb calls and
    # no read verb does.
    return verb(service, context, request)
