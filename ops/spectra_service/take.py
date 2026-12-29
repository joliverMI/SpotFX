"""A room take's deadline, and what this service does when it passes.

`room take` names 1 to 120 minutes.  This module writes that deadline down
before the take is asked for, and `check` (every `CHECK` seconds,
from a thread of its own in `server.py`) keeps it:

* a take this service made is released at its deadline;
* a run that is really active past the deadline adds `LONGER` seconds at a
  time and `LONGEST` in all; a run still active then is reported, and the
  room is released when it ends;
* a room held by a take this service did not make is reported once, and
  never touched: it may be his own show.

WHOSE TAKE IT IS comes from the ownership record's own history and nothing
else.  A hold is named by the stamp of the `handover_commit` that began it,
so a room that was given back and taken again by somebody else is never
mistaken for this service's, however the deadline file reads.  Which hold a
request became is told by the id the request carried: Spectra writes it into
the `handover_begin` row.

The deadline is this service closing its own loop, not a call from the crew:
crew access, the testing switch and the sleeping switch gate the take, and
none of them holds back its release.  Global dry-run mode does.
"""
import contextlib
import json
import os
import re
import secrets
import sys
import threading

from . import gates
from .errors import Busy, Context, Failed
from .records import stamp, write_json_whole

#: Seconds.  How often a deadline is looked at, what a run that is really
#: active past one adds, the most that such runs add in all, how long past
#: one a room may stay held before that is said (long enough for a restart or
#: a handover to finish), and how often it is said again while it is.
CHECK = 15
LONGER = 600
LONGEST = 4 * 3600
LATE = 180
AGAIN = 3600

#: The deadline file is read, changed and written back under this.
LOCK = threading.Lock()

#: Seconds from the request within which a handover of ours begins.  Before it
#: writes the beginning down, Spectra looks the caller up, waits for Home
#: Assistant's answer and then as long as `SPECTRA_PRETAKE_SETTLE_MS` says:
#: about 50 seconds together at the worst (`pretake_ping`'s timeouts and
#: `config.pretake_settle_ms`). That leaves out the two checks a take makes
#: before it begins, `readiness_refusal` and, when the record names the other
#: engine, `other_engine_writing` (up to four bridge reads half a second
#: apart), so the true worst case is a few seconds more. The id tells whose a
#: handover is, so this has room to spare: too short a time would leave a take
#: of ours held.
BEGAN_WITHIN = 180

ASKED = re.compile(r'handover: REQUESTED to=\S+ by (?P<who>.*)')


def path(service):
    return os.path.join(service.config["state_dir"], "room-take.json")


def load(service):
    try:
        with open(path(service)) as file:
            state = json.load(file)
    except (OSError, ValueError):
        return {}
    return state if isinstance(state, dict) else {}


def keep(service, state):
    """Write the file.  A disk that takes no more is said and never raised:
    what is on file already still names the take and a deadline."""
    try:
        write_json_whole(path(service), state)
    except OSError as error:
        print(f"room take: {type(error).__name__}: {error}", file=sys.stderr, flush=True)


# Reading the ownership record's history.

def history(ownership):
    rows = ownership.get("history") if isinstance(ownership, dict) else None
    return [row for row in rows or [] if isinstance(row, dict)
            and isinstance(row.get("at"), (int, float))]


def hold(ownership):
    """The `handover_commit` row that began the hold the room is under now,
    or None when Spectra does not hold it.

    The record keeps its last fifty rows (`light_ownership.HISTORY_LIMIT`).
    Nothing is added while she holds the room, so the row is still in it; if
    it ever is not, `check` says so and releases nothing.
    """
    if gates.room_owner(ownership) != "spectra":
        return None
    commits = [row for row in history(ownership) if row.get("event") == "handover_commit"]
    return commits[-1] if commits else None


def still_ours(take, ownership):
    """Whether the room is still under `take`'s own hold."""
    now_held = hold(ownership)
    return now_held is not None and now_held["at"] == take["hold"]


def began(ownership, attempt):
    """What came of `attempt`: the row it was committed in, the row it began
    in while it is still under way, or None.

    Only a handover whose beginning carries the attempt's own id is ours: the
    time alone cannot tell it from a stranger's that came right after a request
    that was lost.  It must also have begun within `BEGAN_WITHIN` of the
    request.  An attempt that was never `posted` asked for nothing.  One
    handover runs at a time, so the next row that ends one ends ours.
    """
    posted, wanted, begin = attempt.get("posted"), attempt.get("request_id"), None
    if posted is None or not wanted:
        return None
    for row in history(ownership):
        event = row.get("event")
        if begin is None:
            if (event == "handover_begin" and row.get("request_id") == wanted
                    and posted <= row["at"] <= posted + BEGAN_WITHIN):
                begin = row
        elif event == "handover_commit":
            return row
        elif event in ("handover_abort", "handover_recovered"):
            return None
    return begin


# Around `room take`.

def arm(service, context, reason, minutes):
    """Write the deadline down before the take is asked for, and return what
    `settle` needs.  A deadline that cannot be written means no take."""
    now = service.system.now()
    attempt = {"asked": now, "until": now + minutes * 60, "minutes": minutes, "reason": reason,
               "task": context.task, "user": context.user, "request_id": secrets.token_hex(8)}
    write_down(service, attempt)
    return attempt


def posting(service, attempt):
    """Write down that the request goes out now.  An attempt left on file by a
    service that died before this never reached Spectra, so whatever hold
    came next is somebody else's."""
    attempt["posted"] = service.system.now()
    write_down(service, attempt)


def write_down(service, attempt):
    with LOCK:
        state = load(service)
        state["attempt"] = attempt
        try:
            write_json_whole(path(service), state)
        except OSError as error:
            raise Failed("the deadline could not be written down, so the room was not taken: "
                         f"{type(error).__name__}") from None


@contextlib.contextmanager
def asking(service):
    """While Spectra is deciding, `check` leaves the attempt alone: until the
    answer is in, a hold that has just begun may be somebody else's."""
    service.asking_room = True
    try:
        yield
    finally:
        service.asking_room = False


def settle(service, attempt, code, body):
    """After the take's answer: the deadline it is held to, or None when the
    room was not taken.

    A refusal is Spectra's word that nothing began.  Any other answer that is
    not a yes, none at all included, is settled by the record as it reads
    now: a take that shows there may still land, and its deadline stands.
    One that does not show, or a record that cannot be read, is let go,
    because the next take could be anybody's and would be released as ours.
    It stays on file marked `let_go`, for `report_other` to know it by.

    A yes is Spectra's word that the hold in the record it carries is ours,
    however long she took to begin it.  The record read a moment later could
    show a hold that somebody else has begun since.  That is so of a 200.  A
    202, which this service never asks for (`wait` is always true), carries
    the record from before the handover.
    """
    said = body.get("record") if code in (200, 202) and isinstance(body, dict) else None
    ownership = said if isinstance(said, dict) else service.ownership()
    with LOCK:
        state = load(service)
        if code in (200, 202):
            attempt["until"] = service.system.now() + attempt["minutes"] * 60
        state["attempt"] = attempt
        held = code in (200, 202) or (not 400 <= code < 500 and began(ownership, attempt))
        if held:
            promote(state, ownership, answered_yes=code in (200, 202))
        elif 400 <= code < 500:
            state.pop("attempt")
        else:
            attempt["let_go"] = True
        keep(service, state)
        return attempt["until"] if held else None


def promote(state, ownership, answered_yes=False):
    """Turn an attempt into the take it became.  True when it did."""
    attempt, now_held = state.get("attempt"), hold(ownership)
    if not attempt or attempt.get("let_go") or not now_held:
        return False
    posted = attempt.get("posted")
    if (not (answered_yes and posted is not None and now_held["at"] >= posted)
            and began(ownership, attempt) != now_held):
        return False
    state["take"] = {**attempt, "hold": now_held["at"]}
    state.pop("attempt")
    return True


# Giving it back.

def give_back(service, reason):
    """Ask Spectra to release the room.  (released, unconfirmed, code, body).

    207 is a release that landed and could not be verified: the room is
    given back, and `unconfirmed` says which devices did not confirm it.
    """
    code, body = service.system.http(
        "POST", service.app_url("spectra") + "/api/ownership/release", {"reason": reason},
        timeout=service.config["restart_wait"])
    released = code in (200, 202, 207)
    unconfirmed = None
    if code == 207:
        problems = body.get("problems") if isinstance(body, dict) else None
        unconfirmed = service.clean(problems) or "Disco Lights did not say which devices"
    if released:
        with LOCK:
            state = load(service)
            if [name for name in ("take", "attempt") if state.pop(name, None)]:
                keep(service, state)
    return released, unconfirmed, code, body


def running(service):
    """What is really running in the room now: plain reasons, empty for none.

    A declared test is not counted.  It is a claim with its own lifetime that
    outlives the work it names.  What cannot be read is not counted either,
    so a Spectra that answers nothing cannot hold a take open for ever.
    """
    def read(path):
        code, body = service.system.http("GET", service.app_url("spectra") + path)
        return body if code == 200 and isinstance(body, dict) else {}

    reasons = []
    if (read("/api/engine/status").get("night_run") or {}).get("active"):
        reasons.append("a night run is active")
    if read("/api/rooms/capture-queue").get("running"):
        reasons.append("a capture queue is running")
    for source in read("/api/test-session").get("sources") or []:
        if isinstance(source, dict) and source.get("kind") in ("run", "auto"):
            reasons.append(str(source.get("label") or source.get("key")))
    return reasons


def who_asked(service, ownership, commit):
    """Who asked for a take, from the caller line Spectra logs for each one."""
    begun = [row["at"] for row in history(ownership)
             if row.get("event") == "handover_begin" and row["at"] <= commit["at"]]
    if not begun:
        return "who asked is not in the record"
    # Spectra names the caller, asks Home Assistant to get ready, and only
    # then writes the beginning down.
    done = service.system.run(service.system.journalctl + [
        "-u", "spectra.service", "--since", f"@{int(begun[-1]) - 60}",
        "--until", f"@{int(begun[-1]) + 1}", "--no-pager", "-o", "cat"], timeout=30)
    asked = ASKED.findall(done.out) if done.ok else []
    if not asked:
        return "who asked is not in the journal"
    if "IN-PROCESS" in asked[-1]:
        return "Disco Lights itself asked for it"
    agent = re.search(r'ua="([^"/ ]*)', asked[-1])
    name = agent.group(1) if agent else ""
    return {"Mozilla": "asked for from a browser",
            "HomeAssistant": "asked for by Home Assistant"}.get(name, "asked for by a program")


# The check.

def check(service):
    """One look.  Reads the record; releases only a take of this service's
    own whose deadline has passed with nothing running."""
    if service.dry or service.asking_room:
        return
    ownership = service.ownership()
    owner = gates.room_owner(ownership)
    if owner is None:
        return overdue(service, load(service).get("take"), "Disco Lights does not say who holds the room")
    if owner == gates.HANDING_OVER or ownership.get("handover"):
        return overdue(service, load(service).get("take"), "a handover is part way through")
    now, commit = service.system.now(), hold(ownership)
    if owner == "spectra" and commit is None:
        return overdue(service, load(service).get("take"),
                       "the ownership record no longer shows whose take the room is under")
    with LOCK:
        state = load(service)
        before = json.dumps(state, sort_keys=True)
        promote(state, ownership)
        if state.get("take") and not still_ours(state["take"], ownership):
            state.pop("take")
        unreported = commit and not state.get("take") and state.get("reported") != commit["at"]
        attempt = state.get("attempt")
        # Kept until the hold it may have become is reported (`report_other`).
        ended = attempt and not unreported and now > attempt["asked"] + LATE and state.pop("attempt")
        if json.dumps(state, sort_keys=True) != before:
            keep(service, state)
    if ended and not ended.get("let_go"):
        service.records.announce(
            deadline_context(ended), "NOTE", f"the take asked for at {stamp(ended['asked'])} was cut short: it "
            "does not hold the room, and its deadline is dropped")
    if state.get("take"):
        if now >= state["take"]["until"]:
            at_deadline(service, state["take"])
    elif unreported:
        report_other(service, ownership, commit, attempt)


def deadline_context(take):
    context = Context(take["user"], take["task"])
    context.how = "the take's own deadline"
    return context


def at_deadline(service, take):
    context, start = deadline_context(take), service.system.now()
    reasons, until = running(service), service.system.now() + LONGER
    first = take.get("first", take["until"])
    if reasons and until > first + LONGEST:
        # Not released all the same: the run may be a real one, and the lights
        # would change under it.
        overdue(service, take, f"{'; '.join(reasons)}, more than {LONGEST // 3600} hours past the deadline "
                f"it was taken with, {stamp(first)}. It is not extended again, and `room release` ends "
                "it by hand")
        return
    if reasons:
        change(service, take, until=until, first=first, said=None)
        service.records.step(context, "extend room take", start, service.system.now(),
                             because=reasons, until=stamp(until), result="done")
        service.records.announce(
            context, "NOTE", f"the take's deadline passed while {'; '.join(reasons)}, so the room "
            f"is held until {stamp(until)}")
        return
    try:
        with service.only_one():
            # Read again: the reads above took a while, and a hold that has
            # changed hands since is not this service's to end.
            if not still_ours(take, service.ownership()):
                return
            released, unconfirmed, code, body = give_back(service, "spectra service: deadline")
    except Busy:
        # Not in the middle of a deploy that is restarting Spectra.
        overdue(service, take, "another run of this service is under way")
        return
    if not released:
        overdue(service, take, f"Disco Lights did not release it (status {code}: {service.clean(body)})")
        return
    end = service.system.now()
    service.records.step(context, "release room at its deadline", start, end, end - start,
                         code=code, result="done")
    service.records.announce(
        context, "RELEASE", f"the {take['minutes']}-minute take reached its deadline with nothing "
        "running, and the room is back under its own owners" + unconfirmed_words(unconfirmed))


def overdue(service, take, why):
    """Say that a take is held past its deadline, and what stands in the way,
    and again every `AGAIN` seconds that it still is.  `check` goes on trying."""
    now = service.system.now()
    if not take or now < max(take["until"] + LATE, (take.get("said") or 0) + AGAIN):
        return
    change(service, take, said=now)
    context = deadline_context(take)
    service.records.step(context, "release room at its deadline", take["until"], now,
                         result="failed: not released", why=why)
    service.records.announce(
        context, "NOTE", f"the take's deadline was {stamp(take['until'])} and the room is not "
        f"released yet: {why}. The service goes on trying")


def unconfirmed_words(unconfirmed):
    return f"; Disco Lights could not confirm it on every device: {unconfirmed}" if unconfirmed else ""


def change(service, take, **more):
    """Change the take on file, unless it was given back in the meantime."""
    with LOCK:
        state = load(service)
        if (state.get("take") or {}).get("hold") == take["hold"]:
            state["take"].update(more)
            keep(service, state)


def report_other(service, ownership, commit, attempt):
    """Say once that the room is held by a take this service did not make, or
    by one it cannot be sure of: its own `attempt` that was let go."""
    # The switch's own come-back begins a hold too.  It is asked for through
    # this service, announced as it happens, and names no deadline.
    if "(from engine)" not in str(commit.get("detail")):
        if running(service):
            return          # a run's own take is given back by the run; looked at again after it
        whose = f"a take this service did not make ({who_asked(service, ownership, commit)}). It is left alone"
        if attempt and began(ownership, attempt) == commit:
            whose = (f"what may be the take {attempt['task']} asked for at {stamp(attempt['asked'])}, which "
                     "got no answer. Nothing here releases it; `room release` does")
        service.records.announce(
            Context("spectra service", "-"), "NOTE",
            f"Disco Lights has held the room since {stamp(commit['at'])} by {whose}")
    with LOCK:
        state = load(service)
        state["reported"] = commit["at"]
        keep(service, state)


def shown(service):
    """The take this service holds, for `status`, or None."""
    take = load(service).get("take")
    return take and {"task": take["task"], "reason": take["reason"], "minutes": take["minutes"],
                     "until": stamp(take["until"])}


def watch(service):
    """The thread.  Looks once at start, so a deadline that passed while the
    service was down is kept as soon as it is up."""
    while True:
        try:
            check(service)
        except Exception as error:
            print(f"take watch: {type(error).__name__}: {error}", file=sys.stderr, flush=True)
        service.system.sleep(CHECK)
