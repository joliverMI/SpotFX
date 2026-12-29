"""The calls the crew's engine switch makes on Disco Lights.

The switch moves the lights between Disco Lights (the code under `spectra/`)
and the new engine and back.  On this side it needs five things:

* `switch_state` — who holds the lights, the switch counter, any handover in
  flight, and the last stand-down report this service stored.  A read, so
  it answers with the master switch off.
* `stand_down` — `POST /api/ownership/stand-down {"switch": N}`: the record
  names `engine` at N and Disco Lights stops drawing.
* `come_back_ask` — the yes for a switch back, asked while the new engine
  still draws.  It passes the gate a live `come_back` passes, sends Disco
  Lights nothing, and keeps the yes `KEPT_S` for the steps its question lists.
* `come_back` — `POST /api/ownership/come-back {"switch": N,
  "other_side_stopped": true}`: Disco Lights takes the lights back from
  `engine` at exactly N.  Disco Lights' answer is passed through as it
  came, redacted, with its report on the strips (read just before the
  take) also lifted to `strips` and `strip_warning`.
* `switch_export` — light settings, delays, roles, house modes, seasons and
  the allowed Hue bulbs for the copy step, through `redact.scrub`.  A read.

`come_back` is the switch's last order on the way back, sent after the new
engine has stopped, so a phone asked at that moment leaves the lights still
or dark until the tap.  `come_back_ask` moves the question before the stop,
and an Allow tapped on the phone covers what the question lists and nothing
else, for that task and account: the come-back at that counter, that same order once more if
it failed, one stand-down at the next counter (whether or not the come-back
went), and that stand-down once more if its report leaves a sender open.  A later ask
drops the whole yes, and so does a stand-down that goes through, but for that
one repeat.  With the testing switch open nobody is asked, so nothing is kept.

The three live calls sit under the gates every live verb has: the master
switch, then the House testing switch or his tap on this exact step, and
waiting while the house sleeps (`Service.authorize`).  Before any of that is
asked, each is checked against the ownership record's own rules
(`gates.switch_refused`), the busy check restarts share and the night
rule: no switch runs between 22:30 and 08:30, either way, because a
stand-down at night would leave the new engine holding the lights until a
come-back is allowed again in the morning.  A dry run sends nothing, so the
night rule does not stop it; its plan says a live call would be refused.

Disco Lights checks a shared secret on both routes (`SPECTRA_SWITCH_TOKEN`
in its own environment), sent as `Authorization: Bearer`.  The service
reads the same value at call time from `switch_token_file`, only when that
file is its own and mode 600 (`core.read_token`), and never writes it
anywhere: `Service.switch_token` adds it to the secrets every record and
answer is scrubbed with, and a missing or refused file is a refusal of a
live call before anyone is asked.  A dry run needs no secret.

A come-back that lands writes RELEASE after its END, as `room release`
does: the stand-down's BEFORE opened an action in his room that lasts as
long as the new engine holds the lights.
"""
import json
import os

from . import config as conf
from . import gates, redact
from .core import LIVE
from .errors import Failed, Refused, Waiting
from .records import new_run_id, stamp, write_json_whole

LAST_STAND_DOWN = "last-stand-down.json"
#: Seconds.  The switch stops and proves the new engine between its yes and its come-back.
KEPT_S = 300
NIGHT = "%02d:%02d and %02d:%02d" % (*conf.NIGHT_START, *conf.NIGHT_END)
NEEDS = ("the House testing switch open or his tap, with the house awake, and not between "
         + NIGHT)


def counter(request):
    """The switch counter a call carries: a whole number from 1."""
    value = request.get("switch")
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise Refused("name the switch counter, a whole number from 1")
    return value


def last_stand_down_path(service):
    return os.path.join(service.config["state_dir"], LAST_STAND_DOWN)


def last_stand_down(service):
    """The stored report of the last live stand-down, None when there has
    been none, or the reason it cannot be read."""
    try:
        return json.loads(gates.read_plain(last_stand_down_path(service), 4_000_000))
    except FileNotFoundError:
        return None
    except (OSError, UnicodeDecodeError, ValueError) as error:
        return {"error": f"the stored report cannot be read: {type(error).__name__}"}


# ---------------------------------------------------------------- the reads

def switch_state(service, context, request):
    ownership = service.ownership()
    owner = gates.room_owner(ownership)
    state = {"last_stand_down": last_stand_down(service)}
    if owner is None:
        state.update(readable=False, owner=None, switch=None, in_flight=None,
                     why="Disco Lights' ownership record cannot be read")
        return state
    handover = ownership.get("handover")
    state.update(readable=True, owner=owner, switch=ownership.get("switch", 0),
                 in_flight=owner == gates.HANDING_OVER or bool(handover),
                 handover=service.clean(handover), armed=ownership.get("armed"),
                 updated_at=ownership.get("updated_at"))
    return state


def switch_export(service, context, request):
    """Each source as `{"source", "present", "data"}` or with an `error`;
    `complete` only when every source was read.  The ids a copy must follow
    (scene, colour set, category, entertainment area) are kept; every value
    hidden is listed in `hidden`, so a hidden field is never read as empty."""
    repo = service.config["repo"]
    sources, raw, absent, unreadable = {}, [], [], []
    for name, relative, keep in conf.EXPORT_SOURCES:
        entry = {"source": relative, "present": True}
        try:
            parsed = json.loads(gates.read_plain(os.path.join(repo, relative),
                                                 conf.EXPORT_MOST, whole=True))
            raw.append(parsed)
            if keep is not None:
                if not isinstance(parsed, dict):
                    raise ValueError("not an object")
                parsed = {key: parsed.get(key) for key in keep}
            entry["data"] = parsed
        except FileNotFoundError:
            entry.update(present=False, data=None)
            absent.append(name)
        except (OSError, UnicodeDecodeError, ValueError) as error:
            entry.update(data=None, error=f"cannot be read: {error}"[:200])
            unreadable.append(name)
        sources[name] = entry
    secrets = [service.token, *service.records.secrets, *redact.named_secrets(raw)]
    cleaned = redact.scrub(sources, secrets, keep_ids=True)
    for entry in cleaned.values():
        entry["hidden"] = redact.hidden_paths(entry.get("data"))
    return {"export": cleaned, "complete": not absent and not unreadable,
            "absent": absent, "unreadable": unreadable, "at": stamp(service.system.now())}


# ---------------------------------------------------------------- the live calls

def no_secret(service, why):
    """Why there is no shared secret to send, in a plain clause."""
    path = service.config["switch_token_file"]
    if why:
        return f"the shared secret in {path} is not used: {why}"
    return (f"there is no shared secret in {path}, and Disco Lights refuses a stand-down or a "
            "come-back without it")


def ready(service, context, switch, coming_back):
    """Every check a live call makes before his yes is asked, in order: the
    master switch, the record's own rules, the busy check, the night rule,
    and the shared secret.  Returns (ownership, the secret, what a live call
    sent now would be refused for).

    A dry run sends nothing, so the last two do not stop it: it needs no
    secret and rehearses at night too.  It still reads both, and its plan
    says which of them a live call sent now would be refused for.
    """
    gates.require_access(service.crew_access())
    ownership = service.ownership()
    refused = gates.switch_refused(ownership, switch, coming_back)
    if refused:
        raise Refused(f"{refused}, so nothing is sent")
    from . import verbs     # at call time: verbs imports this module for its menu
    busy = verbs.busy_because(service)
    if busy:
        raise Refused(f"{busy}, so the lights do not change engine until it finishes")
    dry = context.dry or service.dry
    live_refused = []
    if gates.in_night(service.system.localtime()):
        live_refused.append(f"no switch between engines runs between {NIGHT}")
        if not dry:
            raise Refused(f"{live_refused[-1]}, so nothing is sent")
    token, why = service.switch_token()
    if not token:
        live_refused.append(no_secret(service, why))
        if not dry:
            raise Refused(f"{live_refused[-1]}, so nothing is sent")
    return ownership, token, live_refused


def come_back_step(switch):
    """The one name of a come-back at this counter, at his phone and in the
    kept yes: asked ahead or at the order, it is the same step."""
    return f"come back from the new engine at switch {switch}"


def stand_down_step(switch):
    return f"stand down for the new engine at switch {switch}"


def covered_by_one_yes(switch):
    """What the question of `come_back_ask` lists, as the steps it covers and
    how many times each.  Its words and this table change together."""
    return {come_back_step(switch): 2,           # the switch back, and once more if it failed
            stand_down_step(switch + 1): 2}      # the lights back to the new engine, and once more for an open sender


def covered_words(switch):
    return (f"switch back from the new engine to Disco Lights (switch {switch}). For "
            f"{KEPT_S // 60} minutes, Allow covers four things: (1) the switch back; (2) the same "
            "order once more, if it fails; (3) one order giving the lights back to the new engine, "
            "whether or not the switch back went through; (4) that order once more, if a sender "
            "stays open. The new engine goes on drawing until you answer.")


def spend(service, context, step):
    """Spend this step's part of a kept yes, whatever let the call through, and
    refuse a call that only a kept yes let through and finds none left.  True
    when the yes covered this call."""
    spent = service.kept.use(context, step)
    if (context.how or "").startswith("kept yes") and not spent:
        raise Waiting("the yes asked ahead has run out or was used; send this again")
    return spent


def after_stand_down(service, step, covered, code, landed):
    """What is left of a kept yes once a stand-down was sent.  A step's second
    time is listed for one thing only: its report left a sender open (207)."""
    if landed and covered and code == 207:
        service.kept.only(step)
    elif landed:
        service.kept.drop()      # the lights changed hands: nothing asked before this is left to do
    elif covered:
        service.kept.end(step)


def unfinished(verb, code):
    """The END line for a call that did not land."""
    if code == 0:
        return f"Disco Lights did not answer the {verb}; whether the record moved is not known"
    return f"the {verb} was refused or failed ({code})"


def refusal(service, verb, code, body):
    """The error for a call that did not land, in a plain sentence.  An
    `HTTPException` answers `detail`; the take's own refusals answer
    `error`."""
    strips = ""
    if isinstance(body, dict):
        if "strips" in body:
            strips = f"; {strip_words(service.clean(body))}"
        body = body.get("detail") or body.get("error") or body
    said = service.clean(body)
    if code == 401:
        return Refused(
            f"Disco Lights refused the shared secret from {service.config['switch_token_file']} "
            f"(401): it is not the one Disco Lights holds, or Disco Lights holds none. Nothing "
            "changed")
    if code == 0:
        return Failed(f"Disco Lights did not answer the {verb}; read switch_state to see "
                      "whether the record moved")
    if code in (403, 409, 412, 422):
        return Refused(f"Disco Lights refused the {verb} ({code}): {said}{strips}")
    return Failed(f"the {verb} failed ({code}): {said}{strips}")


def strip_words(answer):
    """Come-back's report on the strips, read just before its take, in one
    clause: Disco Lights' own warning, or that none looked written."""
    warning = answer.get("strip_warning")
    if warning:
        return f"the strips read just before: {warning}"
    return (f"the strips read just before: {len(answer.get('strips') or {})} read, "
            "none looked written")


def stand_down(service, context, request):
    switch = counter(request)
    ownership, token, live_refused = ready(service, context, switch, coming_back=False)
    step = stand_down_step(switch)
    service.authorize(context, LIVE, step,
                      f"hand the lights to the new engine (switch {switch}): Disco Lights "
                      "stops drawing and holds its last picture")
    if context.dry:
        return {"dry_run": True, "would": {
            "post": "/api/ownership/stand-down", "body": {"switch": switch},
            "header": "Authorization: Bearer [hidden]",
            "from": {"owner": gates.room_owner(ownership), "switch": ownership.get("switch", 0)},
            "then": f"the record names engine at switch {switch} and Disco Lights stops drawing",
            "needs": NEEDS,
            "testing": gates.switch_word(*service.testing()),
            "live_would_be_refused": live_refused,
            "keeps": LAST_STAND_DOWN}}
    with service.only_one():
        covered = spend(service, context, step)
        service.records.announce(
            context, "BEFORE",
            f"standing Disco Lights down for the new engine at switch {switch}: the lights hold "
            "their last picture until the new engine draws")
        with service.stepping(context, f"stand down {switch}") as info:
            service.records.announce(context, "START", "the stand-down has begun")
            code, body = service.system.http(
                "POST", service.app_url("spectra") + "/api/ownership/stand-down",
                {"switch": switch}, timeout=service.config["restart_wait"],
                headers={"Authorization": f"Bearer {token}"})
            info["code"] = code
            landed = code in (200, 207) and isinstance(body, dict)
            after_stand_down(service, step, covered, code, landed)
            if not landed:
                service.records.announce(context, "END", unfinished("stand-down", code))
                raise refusal(service, "stand-down", code, body)
            verified = code == 200
            service.records.announce(
                context, "END",
                f"Disco Lights stood down at switch {switch}" if verified else
                f"Disco Lights stood down at switch {switch}, but its report finds something "
                "left open")
        answer = service.clean(body)
        run = {"id": new_run_id(service.system.now()), "kind": "stand down", "task": context.task,
               "user": context.user, "at": stamp(service.system.now()), "switch": switch,
               "result": answer.get("result"),
               "undo": {"action": "come_back", "switch": switch, "other_side_stopped": True}}
        service.records.save_run(run)
        write_json_whole(last_stand_down_path(service), service.clean({
            "at": run["at"], "task": context.task, "run": run["id"], "switch": switch,
            "code": code, "verified": verified, "result": answer.get("result"),
            "owner": answer.get("owner"), "report": answer.get("report")}))
    return {"stood_down": True, "verified": verified, "switch": switch, "run": run["id"],
            "result": answer.get("result"), "owner": answer.get("owner"),
            "report": answer.get("report")}


def come_back_ask(service, context, request):
    switch = counter(request)
    # A new question that gets no yes must not leave an older one standing.  Any caller's
    # question clears it, which can only take authority away.
    if not context.dry:
        service.kept.drop()
    ownership, _token, live_refused = ready(service, context, switch, coming_back=True)
    step = come_back_step(switch)
    # A dry service would answer the caller "done", and the switch stops the engine on that word.
    if service.dry and not request.get("dry_run"):
        raise Refused("the service is in dry-run mode, so no yes is asked or kept")
    service.authorize(context, LIVE, step, covered_words(switch))
    if context.dry:
        return {"dry_run": True, "would": {
            "ask": covered_words(switch), "covers": covered_by_one_yes(switch), "keeps_for_s": KEPT_S,
            "from": {"owner": gates.room_owner(ownership), "switch": ownership.get("switch", 0)},
            "then": "nothing is sent; the yes is kept for what the question lists",
            "needs": NEEDS,
            "testing": gates.switch_word(*service.testing()),
            "live_would_be_refused": live_refused}}
    # Only an Allow tapped on the phone is kept.  An open testing switch can close, or its
    # panel go quiet, before the order, and each order is then judged as it stands.
    kept_for = 0
    if context.how == "tapped":
        service.kept.keep(context, covered_by_one_yes(switch), KEPT_S)
        kept_for = KEPT_S
    return {"asked": "come_back", "switch": switch, "how": context.how, "kept_for_s": kept_for}


def come_back(service, context, request):
    switch = counter(request)
    if request.get("other_side_stopped") is not True:
        raise Refused("a come-back carries the switch's word that the new engine has stopped "
                      "(other_side_stopped: true)")
    ownership, token, live_refused = ready(service, context, switch, coming_back=True)
    step = come_back_step(switch)
    service.authorize(context, LIVE, step,
                      f"take the lights back from the new engine (switch {switch}): Disco "
                      "Lights draws again")
    if context.dry:
        return {"dry_run": True, "would": {
            "post": "/api/ownership/come-back",
            "body": {"switch": switch, "other_side_stopped": True, "wait": True},
            "header": "Authorization: Bearer [hidden]",
            "from": {"owner": gates.room_owner(ownership), "switch": ownership.get("switch", 0)},
            "then": "Disco Lights takes the lights back and draws again",
            "needs": NEEDS,
            "testing": gates.switch_word(*service.testing()),
            "live_would_be_refused": live_refused}}
    with service.only_one():
        # Spent here and not in `authorize`, so a call that found another run under way keeps it.
        spend(service, context, step)
        service.records.announce(
            context, "BEFORE",
            f"bringing Disco Lights back from the new engine at switch {switch}: lights change")
        with service.stepping(context, f"come back {switch}") as info:
            service.records.announce(context, "START", "the come-back has begun")
            code, body = service.system.http(
                "POST", service.app_url("spectra") + "/api/ownership/come-back",
                {"switch": switch, "other_side_stopped": True, "wait": True},
                timeout=service.config["restart_wait"],
                headers={"Authorization": f"Bearer {token}"})
            info["code"] = code
            # `wait: true` is sent, so 200 is the one answer that means it landed.
            if code != 200 or not isinstance(body, dict):
                service.records.announce(context, "END", unfinished("come-back", code))
                raise refusal(service, "come-back", code, body)
            service.kept.end(step)      # it landed, so there is no failed order to send again
            answer = service.clean(body)
            service.records.announce(
                context, "END", f"Disco Lights holds the lights again ({answer.get('result')})"
                + (f"; {strip_words(answer)}" if "strips" in answer else ""))
            # The stand-down's BEFORE opened an action in his room that runs
            # for as long as the new engine holds the lights; `room release`
            # closes its own the same way.  Only a come-back that landed
            # writes it: after any other answer the room is not back.
            service.records.announce(context, "RELEASE", "the room is back with Disco Lights")
        run = {"id": new_run_id(service.system.now()), "kind": "come back", "task": context.task,
               "user": context.user, "at": stamp(service.system.now()), "switch": switch,
               "result": answer.get("result"),
               "undo": {"action": "stand_down", "switch": switch + 1}}
        service.records.save_run(run)
    return {"came_back": True, "switch": switch, "run": run["id"],
            "result": answer.get("result"), "strips": answer.get("strips"),
            "strip_warning": answer.get("strip_warning"), "answer": answer}
