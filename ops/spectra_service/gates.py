"""The gates, as functions of their inputs.

Every judgement the service makes about whether something may happen lives
here as a pure function, so each one can be tested on its inputs alone and
read without following a request through the server.  The verbs ask; this
module answers; nothing here performs anything.

The gates, and where each comes from:

* the master switch `input_boolean.spectra_crew_access` — missing or
  unreadable is OFF, so an unreachable Home Assistant is never permission;
* the sleeping switch `input_boolean.sleeping`;
* the House testing switch, judged EXACTLY as
  `/home/javi/fleet-spotfx/data/house-testing/gate.py` judges it, down to
  its thresholds: `state == "open"`, `0 < until - now < 86400`,
  `-5 <= now - checked < 180`, and the house not asleep (and not
  unreadable).  Its one deliberate difference is where "asleep" comes from:
  `gate.py` reads Spectra's own `/api/house-audio`, the service reads
  `input_boolean.sleeping` from Home Assistant, because the service must
  still judge the switch when Spectra is the thing being restarted;
* the held-deploy list `storage/spectra/held_deploys.json` — his list, and
  only his tap writes it;
* the room's owner and the two-writer check;
* the night rule: between 22:30 and 08:30 no fixture is switched from off
  to on, so a take that would light a dark room is refused outright;
* order 27: no audio while the house sleeps.
"""
import json
import os
import stat
import time

from . import config
from .errors import Off, Refused, Waiting

#: gate.py's own thresholds, named so a reader can see they are the same.
TESTING_LONGEST = 86400     # `until` further ahead than this is not believable
TESTING_STALE = 180         # the panel must have checked the state this recently
TESTING_SKEW = 5            # a `checked` this far in the future is still allowed


class NotPrivate(OSError):
    """A secret's file that another account could read or replace."""


def read_plain(path, limit=64_000, whole=False, private=False):
    """The text of a small plain file another account wrote.

    `O_NOFOLLOW` so a symlink planted where the state file goes cannot aim
    the read somewhere else, and a check that it is a regular file so a
    fifo cannot hang the service.  `whole` refuses a file longer than
    `limit` instead of reading its first `limit` bytes, for a reader that
    would otherwise take a cut-off file for a broken one.

    `private` is for a file that holds a secret: it raises `NotPrivate`
    unless the file belongs to the account the service runs as and has no
    group or other permission bit (mode 600, or 400).  Whoever can read
    it holds the secret, and whoever can write it chooses what the service
    sends.  The mode and owner are judged on the descriptor that is then
    read, so the file cannot be swapped between the check and the read.
    """
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as file:
        info = os.fstat(file.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise OSError("not a plain file")
        if private and info.st_uid != os.getuid():
            raise NotPrivate("it belongs to another account; it must be this service's own, "
                             "mode 600")
        if private and info.st_mode & 0o077:
            raise NotPrivate(f"other accounts may open it (mode {stat.S_IMODE(info.st_mode):o}); "
                             "it must be mode 600")
        if whole and info.st_size > limit:
            raise OSError(f"larger than {limit} bytes")
        return file.read(limit).decode()


# The master switch.

def crew_access_off_because(state):
    """None while crew access is on; otherwise why the service will only
    answer `status`.  `state` is the switch's word, or None if unreadable."""
    if state == "on":
        return None
    if state is None:
        return "the crew access switch cannot be read, so the service only answers status"
    return "Spectra crew access is off, so the service only answers status"


# The House testing switch.

def judge_testing(state, now, asleep):
    """(open, why), judged exactly as `data/house-testing/gate.py` judges it.

    `state` is the parsed `testing/state.json` (or None when it could not be
    read); `asleep` is True, False or None for unreadable.
    """
    if not isinstance(state, dict):
        return False, "the testing state cannot be read"
    if state.get("state") != "open":
        return False, f"testing is closed (state is {state.get('state')})"
    try:
        until, checked = float(state["until"]), float(state["checked"])
    except (KeyError, TypeError, ValueError):
        return False, "the testing state cannot be read"
    if not 0 < until - now < TESTING_LONGEST:
        return False, "the testing time has ended or is not believable"
    if not -TESTING_SKEW <= now - checked < TESTING_STALE:
        return False, "the testing panel has not checked the state in the last 3 minutes"
    if asleep is not False:
        return False, "the house is sleeping or the sleeping switch cannot be read"
    return True, "open"


def read_testing(testing_dir):
    """The parsed testing state, or None when it cannot be read."""
    try:
        return json.loads(read_plain(os.path.join(testing_dir, "state.json")))
    except (OSError, UnicodeDecodeError, ValueError):
        return None


def switch_word(testing_open, why):
    """What a steps line says of the switch."""
    if testing_open:
        return "open"
    return "not read" if "cannot be read" in why else f"closed: {why}"


# The night rule.

def in_night(when):
    """True between 22:30 and 08:30 local, the hours no fixture is switched on.

    `when` is a `time.struct_time`.  The window wraps midnight, so the test
    is "after the start OR before the end", not "between".
    """
    minutes = when.tm_hour * 60 + when.tm_min
    start = config.NIGHT_START[0] * 60 + config.NIGHT_START[1]
    end = config.NIGHT_END[0] * 60 + config.NIGHT_END[1]
    return minutes >= start or minutes < end


# The held-deploy list.

def held_deploys(repo, relative):
    """His held-deploy list as `{commit or pr: reason}`, empty when absent.

    A list that exists but cannot be parsed is NOT empty: it raises, so a
    deploy is refused rather than let through by a broken file.
    """
    path = os.path.join(repo, relative)
    try:
        held = json.loads(read_plain(path))
    except FileNotFoundError:
        return {}
    except (OSError, UnicodeDecodeError, ValueError):
        raise Refused("the held-deploy list cannot be read, so no deploy goes ahead") from None
    if isinstance(held, dict):
        return {str(key): str(value) for key, value in held.items()}
    if isinstance(held, list):
        return {str(item): "held" for item in held}
    raise Refused("the held-deploy list is not a list or an object, so no deploy goes ahead")


def held_because(held, commit, pr=None):
    """Why this deploy is held, or None.

    A commit matches a held entry by prefix in either direction, so a held
    full sha blocks its own short form and a held short sha blocks the full
    one.
    """
    for key, reason in held.items():
        if pr is not None and str(pr) == key.lstrip("#"):
            return f"held: {reason}"
        if len(key) >= 7 and (commit.startswith(key) or key.startswith(commit)):
            return f"held: {reason}"
    return None


# The room.

#: The ownership record's own words (fx/light_ownership.py).  The service is
#: installed apart from the app and cannot import that module, so the words
#: are copied here and a test holds them equal.
HANDING_OVER = "handing-over"
ENGINE = "engine"


def room_owner(ownership):
    """The owner word from Spectra's `GET /api/ownership`, or None."""
    if not isinstance(ownership, dict):
        return None
    owner = ownership.get("owner")
    return str(owner) if owner else None


def two_writers(ownership, liveness):
    """A plain reason when two worlds look like they are both writing, else None.

    The sentinel for the incident this check exists for: the record says
    one world owns the room while the other's render plane reports itself
    live.  Either half missing is "cannot be told", which is a refusal for a
    room verb, not a pass.
    """
    owner = room_owner(ownership)
    if owner is None:
        return "the room's owner cannot be read"
    # Before liveness: liveness is read a moment after the record, and a
    # handover that lands in between leaves a liveness answer that looks
    # settled beside a record that says it is not.
    if owner == HANDING_OVER or ownership.get("handover"):
        return "a handover is part way through"
    if not isinstance(liveness, dict):
        return "the room's liveness cannot be read"
    state = liveness.get("state")
    if owner == "spectra" and state in ("live", "dark"):
        return None
    if owner == "released" and state == "live":
        return "the record says the room is released while the render plane reports itself live"
    if owner != "spectra" and state == "live":
        return f"the record says {owner} owns the room while the render plane reports itself live"
    return None


def switch_refused(ownership, switch, coming_back):
    """Why Disco Lights would refuse this stand-down or come-back, or None.

    The ownership record's own rules (fx/light_ownership.py), judged on
    `GET /api/ownership` before anything is announced or anyone is asked,
    so a call the app would refuse never reaches his phone.  The app still
    judges the call itself; this only saves the asking.

    A stand-down takes a counter newer than the record's, or the record's
    own while `engine` already holds (a repeat after a lost reply).  A
    come-back takes exactly the record's counter, from `engine`.
    """
    owner = room_owner(ownership)
    if owner is None:
        return "the room's owner cannot be read"
    if owner == HANDING_OVER or ownership.get("handover"):
        return "a handover is part way through"
    current = ownership.get("switch", 0)
    if isinstance(current, bool) or not isinstance(current, int):
        return "the record's switch counter cannot be read"
    if coming_back:
        if owner != ENGINE:
            return f"there is nothing to come back from: the record names {owner}"
        if switch != current:
            return f"a come-back carries the record's counter {current}, not {switch}"
        return None
    if switch > current or (switch == current and owner == ENGINE):
        return None
    return f"counter {switch} is not newer than the record's {current}"


# What a verb calls.

def require_access(state):
    reason = crew_access_off_because(state)
    if reason:
        raise Off(reason)


def require_awake(asleep, what="this"):
    """Order 27 and its companions: nothing that makes a sound while he sleeps."""
    if asleep is None:
        raise Refused(f"the sleeping switch cannot be read, so {what} does not go ahead")
    if asleep:
        raise Refused(f"the house is sleeping, so {what} does not go ahead")


def require_not_night(when, what="this"):
    if in_night(when):
        start = "%02d:%02d" % config.NIGHT_START
        end = "%02d:%02d" % config.NIGHT_END
        raise Refused(f"{what} would switch a fixture on between {start} and {end}, which is refused")


def require_room_safe(ownership, liveness):
    reason = two_writers(ownership, liveness)
    if reason:
        raise Refused(f"{reason}, so nothing touches the room until that is sorted out")


def require_waiting_on_yes(testing_open, why):
    """The ordinary live-verb gate when no tap has been taken yet."""
    if not testing_open:
        raise Waiting(f"{why}; open the testing switch or let the phone be asked")


def now_struct(now=None):
    return time.localtime(time.time() if now is None else now)
