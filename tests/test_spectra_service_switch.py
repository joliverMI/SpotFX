"""The engine switch's four calls, against fakes.

The calls and their checks are the switch plan's own: read the switch
state, a read that answers with the master switch off; stand down and come
back, live calls under the service's existing gates with no switch at
night; and an export for the copy step with every Hue sign-in and other
secret removed.  Disco Lights' stand-down and come-back routes check a
shared secret sent as a bearer, so both calls send it, keep it out of every
record, and say plainly when it is missing or refused.

Nothing here reaches Disco Lights, Home Assistant or his phone: `FakeSystem`
answers every HTTP call and records what was sent.
"""
import json
import os
import secrets
import threading
import time
import urllib.request
import uuid

import pytest

from fx import hue_scope, light_ownership
from fx.consts import CONFIGURATION_VERSION
from models.device_category import DeviceCategory
from ops.spectra_service import config as conf
from ops.spectra_service import peer, server, verbs
from ops.spectra_service.errors import Context, Failed, Off, Refused, Waiting
from ops.spectra_service.switch import come_back_step
from ops.spectra_service.system import System
from spectra.models.device_settings import DeviceSettings
from spectra.models.house_mode import (ColorPick, FixtureHook, HouseLibrary, HouseMode,
                                       HouseSettings, HouseTarget, HueLook, ScenePick)
from spectra.models.season import ModeOverlay, Season, SeasonLibrary, SeasonWindow, DateAnchor
from tests.spectra_service_fakes import FakeHA, FakeSystem, FakeTap, build_service, write_testing

STAND_DOWN = "/api/ownership/stand-down"
COME_BACK = "/api/ownership/come-back"
# Read at import, and only its end: `conftest.py` moves the storage folder,
# and each test's own `SCOPE_FILE` again.
HUE_SCOPE_IN_STORAGE = "/".join(hue_scope.SCOPE_FILE.parts[-2:])


def ctx(dry=False):
    return Context("infinitary", "SPEC-12", dry=dry)


def at_local(hour, minute):
    """A timestamp at this local hour, so the night rule can be exercised."""
    day = time.localtime(1_800_000_000)
    return time.mktime((day.tm_year, day.tm_mon, day.tm_mday, hour, minute, 0, 0, 0, -1))


def disco(system, service, owner="spectra", switch=3, handover=None, capturing=False):
    """Disco Lights' two reads the calls make: the ownership record as
    `GET /api/ownership` answers it, and the capture queue."""
    base = service.config["spectra_url"]
    system.answer("GET", base + "/api/ownership", 200,
                  {"owner": owner, "switch": switch, "handover": handover,
                   "updated_at": 1_799_990_000.0, "armed": True, "history": []})
    system.answer("GET", base + "/api/rooms/capture-queue", 200, {"running": capturing})


def secret_file(service, content, mode=0o600):
    """The service's shared-secret file holding `content`, at `mode`."""
    path = service.config["switch_token_file"]
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode), "w") as file:
        file.write(content)
    os.chmod(path, mode)        # whatever the umask took off at creation
    return path


def with_token(service, token=None):
    """A shared secret in the service's token file, as its owner leaves it:
    the service account's own file, mode 600."""
    token = token or secrets.token_urlsafe(32)
    secret_file(service, token + "\n")
    return token


def refused(service, call, body, match):
    """The call is refused outright: not waiting, off or failed, which are
    refusals too as far as `pytest.raises(Refused)` can tell."""
    with pytest.raises(Refused, match=match) as caught:
        verbs.handle(service, ctx(), call, body)
    assert caught.value.status == "refused", caught.value.status
    return str(caught.value)


def posts(system):
    return [(url, body, head) for (method, url, body), head in zip(system.requests, system.headers)
            if method == "POST"]


def stood_down_answer(switch, ok=True):
    """`POST /api/ownership/stand-down`'s answer, as spectra/api/ownership.py
    builds it from spectra/services/stand_down.py's report."""
    return {"result": "stood-down" if ok else "stood-down-unverified", "owner": "engine",
            "switch": switch,
            "report": {"ok": ok, "drawing_stack_down": True, "render_threads": [],
                       "senders_closed": ok, "open_senders": [] if ok else ["porch-rail"],
                       "no_hue_session_open": True,
                       "hue_areas": {"music-group-hue": {"active": False}}}}


def came_back_answer(switch):
    """`POST /api/ownership/come-back`'s answer: the take's own answer, with
    the report on the strips Disco Lights adds to it
    (`stand_down.strips_before_come_back`: `live`, `lm`, `lip` and `fps` off
    each strip's WLED, and a warning naming any strip that looks written)."""
    return {"result": "committed", "to": "spectra",
            "record": {"owner": "spectra", "switch": switch, "handover": None},
            **strips_report()}


def strips_report():
    return {"strips": {"porch-rail": {"live": True, "lm": "DDP", "lip": "192.0.2.5",
                                      "fps": 42, "looks_written": True},
                       "crystal-mapper": {"live": False, "lm": "", "lip": "",
                                          "fps": 0, "looks_written": False}},
            "strip_warning": "porch-rail still looks written: live, with frames arriving "
                             "while Disco Lights sends none. The take goes ahead on the "
                             "switch's word that the other engine stopped."}


def files_under(*folders):
    for folder in folders:
        if os.path.isfile(folder):
            yield folder
            continue
        for root, _dirs, names in os.walk(folder):
            for name in names:
                yield os.path.join(root, name)


# ---------------------------------------------------------------- switch_state

def test_the_state_answers_with_the_master_switch_off(tmp_path):
    """Plan: a read, so it answers with the master switch off."""
    system = FakeSystem()
    service = build_service(tmp_path, system=system,
                            ha=FakeHA({conf.CREW_ACCESS: "off", conf.SLEEPING: "off"}))
    disco(system, service, owner=light_ownership.ENGINE, switch=7)
    state = verbs.handle(service, ctx(), "switch_state", {})
    assert state["owner"] == "engine" and state["switch"] == 7
    assert state["in_flight"] is False and state["last_stand_down"] is None


def test_the_state_names_a_handover_in_flight(tmp_path):
    system = FakeSystem()
    service = build_service(tmp_path, system=system)
    disco(system, service, owner=light_ownership.HANDING_OVER, switch=7,
          handover={"from": "engine", "to": "spectra", "step": "activating"})
    state = verbs.handle(service, ctx(), "switch_state", {})
    assert state["in_flight"] is True and state["handover"]["step"] == "activating"


def test_the_state_says_so_when_the_record_cannot_be_read(tmp_path):
    service = build_service(tmp_path)
    state = verbs.handle(service, ctx(), "switch_state", {})
    assert state["readable"] is False and state["owner"] is None


def test_the_state_carries_the_last_stand_down_report(tmp_path):
    """Plan: the switch reads back Disco Lights' record and its report."""
    system = FakeSystem(now=at_local(14, 0))
    service = build_service(tmp_path, system=system)
    disco(system, service, owner="spectra", switch=3)
    with_token(service)
    write_testing(service)
    system.answer("POST", service.config["spectra_url"] + STAND_DOWN, 207,
                  stood_down_answer(4, ok=False))
    done = verbs.handle(service, ctx(), "stand_down", {"switch": 4})
    disco(system, service, owner=light_ownership.ENGINE, switch=4)
    state = verbs.handle(service, ctx(), "switch_state", {})
    last = state["last_stand_down"]
    assert last["switch"] == 4 and last["verified"] is False and last["run"] == done["run"]
    assert last["report"]["open_senders"] == ["porch-rail"]


# ---------------------------------------------------------------- the gates

@pytest.mark.parametrize("call,body", [("stand_down", {"switch": 4}),
                                       ("come_back", {"switch": 3, "other_side_stopped": True})])
@pytest.mark.parametrize("access", ["off", None])
def test_both_live_calls_are_off_with_the_master_switch(tmp_path, call, body, access):
    system, tap = FakeSystem(now=at_local(14, 0)), FakeTap()
    service = build_service(tmp_path, system=system, tap=tap,
                            ha=FakeHA({conf.CREW_ACCESS: access, conf.SLEEPING: "off"}))
    disco(system, service, owner="spectra" if call == "stand_down" else "engine", switch=3)
    with_token(service)
    write_testing(service)
    with pytest.raises(Off):
        verbs.handle(service, ctx(), call, body)
    assert posts(system) == [] and tap.asked == []


@pytest.mark.parametrize("call,body", [("stand_down", {"switch": 4}),
                                       ("come_back", {"switch": 3, "other_side_stopped": True})])
def test_the_master_switch_is_the_first_answer(tmp_path, call, body):
    """Plan: the master switch, then the rest.  Off is said before anything
    Disco Lights or the token file would say."""
    system = FakeSystem(now=at_local(23, 0))
    service = build_service(tmp_path, system=system,
                            ha=FakeHA({conf.CREW_ACCESS: "off", conf.SLEEPING: "on"}))
    disco(system, service, owner=light_ownership.HANDING_OVER, switch=3,
          handover={"to": "spectra"})
    with pytest.raises(Off):
        verbs.handle(service, ctx(), call, body)
    assert system.requests == []


@pytest.mark.parametrize("call,body", [("stand_down", {"switch": 4}),
                                       ("come_back", {"switch": 3, "other_side_stopped": True})])
@pytest.mark.parametrize("sleeping", ["on", None])
def test_both_live_calls_wait_while_the_house_sleeps_and_never_ask_the_phone(
        tmp_path, call, body, sleeping):
    system, tap = FakeSystem(now=at_local(14, 0)), FakeTap()
    service = build_service(tmp_path, system=system, tap=tap,
                            ha=FakeHA({conf.CREW_ACCESS: "on", conf.SLEEPING: sleeping}))
    disco(system, service, owner="spectra" if call == "stand_down" else "engine", switch=3)
    with_token(service)
    write_testing(service)        # open, but the house asleep closes it
    with pytest.raises(Waiting, match="phone is not asked"):
        verbs.handle(service, ctx(), call, body)
    assert posts(system) == [] and tap.asked == []


@pytest.mark.parametrize("call,body,owner,answer", [
    ("stand_down", {"switch": 4}, "spectra", stood_down_answer(4)),
    ("come_back", {"switch": 3, "other_side_stopped": True}, "engine", came_back_answer(3))])
def test_with_testing_closed_and_the_house_awake_his_phone_is_asked(
        tmp_path, call, body, owner, answer):
    system, tap = FakeSystem(now=at_local(14, 0)), FakeTap(allow=True)
    service = build_service(tmp_path, system=system, tap=tap)
    disco(system, service, owner=owner, switch=3)
    with_token(service)
    write_testing(service, state="closed")
    system.answer("POST", service.config["spectra_url"] + (
        STAND_DOWN if call == "stand_down" else COME_BACK), 200, answer)
    verbs.handle(service, ctx(), call, body)
    assert len(tap.asked) == 1 and len(posts(system)) == 1


@pytest.mark.parametrize("call,body,owner", [
    ("stand_down", {"switch": 4}, "spectra"),
    ("come_back", {"switch": 3, "other_side_stopped": True}, "engine")])
def test_a_tap_he_refuses_sends_nothing(tmp_path, call, body, owner):
    system, tap = FakeSystem(now=at_local(14, 0)), FakeTap(allow="refuse")
    service = build_service(tmp_path, system=system, tap=tap)
    disco(system, service, owner=owner, switch=3)
    with_token(service)
    write_testing(service, state="closed")
    refused(service, call, body, "refused on the phone")
    assert posts(system) == []


@pytest.mark.parametrize("call,body,record,reason", [
    ("stand_down", {"switch": 4}, {"owner": light_ownership.HANDING_OVER, "switch": 3,
                                    "handover": {"to": "spectra"}}, "handover"),
    ("stand_down", {"switch": 3}, {"owner": "spectra", "switch": 3}, "not newer"),
    ("come_back", {"switch": 3, "other_side_stopped": True},
     {"owner": "spectra", "switch": 3}, "nothing to come back from"),
    ("come_back", {"switch": 2, "other_side_stopped": True},
     {"owner": "engine", "switch": 3}, "counter 3, not 2"),
])
def test_a_call_the_record_would_refuse_never_reaches_his_phone(tmp_path, call, body, record,
                                                               reason):
    system, tap = FakeSystem(now=at_local(14, 0)), FakeTap()
    service = build_service(tmp_path, system=system, tap=tap)
    disco(system, service, owner=record["owner"], switch=record["switch"],
          handover=record.get("handover"))
    with_token(service)
    write_testing(service, state="closed")
    refused(service, call, body, reason)
    assert posts(system) == [] and tap.asked == []
    assert not os.path.exists(service.config["channel_status"])


@pytest.mark.parametrize("call,body,owner", [
    ("stand_down", {"switch": 4}, "spectra"),
    ("come_back", {"switch": 3, "other_side_stopped": True}, "engine")])
def test_neither_call_goes_while_a_capture_is_running(tmp_path, call, body, owner):
    system, tap = FakeSystem(now=at_local(14, 0)), FakeTap()
    service = build_service(tmp_path, system=system, tap=tap)
    disco(system, service, owner=owner, switch=3, capturing=True)
    with_token(service)
    write_testing(service)
    refused(service, call, body, "room capture is running")
    assert posts(system) == []


@pytest.mark.parametrize("hour,minute,night", [
    (22, 29, False), (22, 30, True), (2, 0, True), (8, 29, True), (8, 30, False)])
@pytest.mark.parametrize("call,body,owner,path,answer", [
    ("stand_down", {"switch": 4}, "spectra", STAND_DOWN, stood_down_answer(4)),
    ("come_back", {"switch": 3, "other_side_stopped": True}, "engine", COME_BACK,
     came_back_answer(3))])
def test_no_switch_runs_at_night(tmp_path, hour, minute, night, call, body, owner, path, answer):
    """Plan: no switch runs between 22:30 and 08:30, either way, and come back
    keeps the night rule; refused before the testing switch or his phone is
    asked."""
    system, tap = FakeSystem(now=at_local(hour, minute)), FakeTap(allow=True)
    service = build_service(tmp_path, system=system, tap=tap)
    disco(system, service, owner=owner, switch=3)
    with_token(service)
    write_testing(service, state="closed")
    system.answer("POST", service.config["spectra_url"] + path, 200, answer)
    if night:
        refused(service, call, body, "between 22:30 and 08:30")
        assert posts(system) == [] and tap.asked == []
    else:
        done = "stood_down" if call == "stand_down" else "came_back"
        assert verbs.handle(service, ctx(), call, body)[done] is True
        assert len(tap.asked) == 1 and len(posts(system)) == 1


@pytest.mark.parametrize("stopped", [None, False, "true", 1])
def test_a_come_back_needs_the_switchs_word_that_the_engine_stopped(tmp_path, stopped):
    system = FakeSystem(now=at_local(14, 0))
    service = build_service(tmp_path, system=system)
    disco(system, service, owner="engine", switch=3)
    with_token(service)
    write_testing(service)
    refused(service, "come_back", {"switch": 3, "other_side_stopped": stopped},
            "other_side_stopped")
    assert posts(system) == []


@pytest.mark.parametrize("call", ["stand_down", "come_back"])
@pytest.mark.parametrize("value", [None, 0, -1, "4", 4.0, True])
def test_a_call_names_a_whole_counter(tmp_path, call, value):
    service = build_service(tmp_path)
    refused(service, call, {"switch": value, "other_side_stopped": True}, "switch counter")


# ---------------------------------------------------------------- the shared secret

@pytest.mark.parametrize("call,body,owner", [
    ("stand_down", {"switch": 4}, "spectra"),
    ("come_back", {"switch": 3, "other_side_stopped": True}, "engine")])
@pytest.mark.parametrize("content", [None, "", "  \n"])
def test_a_missing_secret_is_refused_by_name_before_anyone_is_asked(tmp_path, call, body,
                                                                   owner, content):
    system, tap = FakeSystem(now=at_local(14, 0)), FakeTap()
    service = build_service(tmp_path, system=system, tap=tap)
    disco(system, service, owner=owner, switch=3)
    if content is not None:
        secret_file(service, content)
    write_testing(service, state="closed")
    said = refused(service, call, body, "no shared secret")
    assert service.config["switch_token_file"] in said
    assert posts(system) == [] and tap.asked == []


@pytest.mark.parametrize("call,body,owner", [
    ("stand_down", {"switch": 4}, "spectra"),
    ("come_back", {"switch": 3, "other_side_stopped": True}, "engine")])
def test_a_secret_other_accounts_may_open_is_refused_by_name_before_anyone_is_asked(
        tmp_path, call, body, owner):
    """A follow-up to the review of #637: the secret's mode 600 was written down and
    not held, so a file the whole machine could read was sent as the bearer.
    The refusal names the file and the mode, and never the value."""
    system, tap = FakeSystem(now=at_local(14, 0)), FakeTap(allow=True)
    service = build_service(tmp_path, system=system, tap=tap)
    disco(system, service, owner=owner, switch=3)
    path = secret_file(service, "correct-horse-battery-staple\n", mode=0o644)
    write_testing(service)
    said = refused(service, call, body, "not used: other accounts may open it")
    assert path in said and "(mode 644)" in said and "it must be mode 600" in said
    assert "correct-horse-battery-staple" not in said
    assert posts(system) == [] and tap.asked == []
    assert not os.path.exists(service.config["channel_status"])


@pytest.mark.parametrize("call,body,owner,path", [
    ("stand_down", {"switch": 4}, "spectra", STAND_DOWN),
    ("come_back", {"switch": 3, "other_side_stopped": True}, "engine", COME_BACK)])
def test_a_secret_disco_lights_refuses_is_said_plainly_and_never_repeated(tmp_path, call, body,
                                                                         owner, path):
    system = FakeSystem(now=at_local(14, 0))
    service = build_service(tmp_path, system=system)
    disco(system, service, owner=owner, switch=3)
    token = with_token(service)
    write_testing(service)
    system.answer("POST", service.config["spectra_url"] + path, 401,
                  {"detail": "stand-down and come-back need the shared bearer"})
    said = refused(service, call, body, "401")
    assert service.config["switch_token_file"] in said and token not in said
    assert not os.path.exists(os.path.join(service.config["state_dir"], "last-stand-down.json"))


@pytest.mark.parametrize("code", [301, 302, 307, 308])
def test_the_real_client_never_follows_a_redirect_with_the_bearer(code):
    """urllib copies every header but the body's onto a redirected request,
    so a redirect would carry the bearer to wherever it pointed."""
    import http.server

    from ops.spectra_service.system import System
    seen = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            seen.append((self.path, self.headers.get("Authorization")))
            self.rfile.read(int(self.headers.get("Content-Length", 0)))
            self.send_response(code)
            self.send_header("Location", "/elsewhere")
            self.send_header("Content-Length", "0")
            self.end_headers()

        do_GET = do_POST

    running = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=running.serve_forever, daemon=True)
    thread.start()
    try:
        status, _ = System().http("POST", f"http://127.0.0.1:{running.server_port}/stand-down",
                                  {"switch": 4}, timeout=10,
                                  headers={"Authorization": "Bearer not-a-real-secret"})
    finally:
        running.shutdown()
        running.server_close()
    assert status == code
    assert seen == [("/stand-down", "Bearer not-a-real-secret")]


# ---------------------------------------------------------------- dry run

def test_a_stand_down_in_dry_run_changes_nothing_and_says_what_it_would_do(tmp_path):
    """Plan: a stand-down in dry run changes nothing and says what it would do."""
    system, tap = FakeSystem(now=at_local(14, 0)), FakeTap()
    service = build_service(tmp_path, system=system, tap=tap, dry_run=True)
    disco(system, service, owner="spectra", switch=3)
    token = with_token(service)
    write_testing(service, state="closed")
    answer = verbs.handle(service, ctx(), "stand_down", {"switch": 4})
    assert answer["dry_run"] is True
    would = answer["would"]
    assert would["post"] == STAND_DOWN and would["body"] == {"switch": 4}
    assert would["header"] == "Authorization: Bearer [hidden]"
    assert would["from"] == {"owner": "spectra", "switch": 3}
    assert token not in json.dumps(answer)
    assert {method for method, _url, _body in system.requests} == {"GET"}
    assert tap.asked == [] and system.commands == []
    assert not os.path.exists(service.config["channel_status"])
    assert os.listdir(os.path.join(service.config["state_dir"], "runs")) == []
    assert not os.path.exists(os.path.join(service.config["state_dir"], "last-stand-down.json"))
    assert not os.path.exists(os.path.join(service.config["public_dir"], "steps.log"))


def test_a_come_back_in_dry_run_changes_nothing(tmp_path):
    system, tap = FakeSystem(now=at_local(14, 0)), FakeTap()
    service = build_service(tmp_path, system=system, tap=tap)
    disco(system, service, owner="engine", switch=3)
    with_token(service)
    write_testing(service)
    answer = verbs.handle(service, ctx(dry=True), "come_back",
                          {"switch": 3, "other_side_stopped": True})
    assert answer["would"]["body"] == {"switch": 3, "other_side_stopped": True, "wait": True}
    assert answer["would"]["live_would_be_refused"] == []
    assert posts(system) == [] and tap.asked == []
    assert not os.path.exists(service.config["channel_status"])


NIGHT_SENTENCE = "no switch between engines runs between 22:30 and 08:30"


@pytest.mark.parametrize("call,body,owner", [
    ("stand_down", {"switch": 4}, "spectra"),
    ("come_back", {"switch": 3, "other_side_stopped": True}, "engine")])
@pytest.mark.parametrize("hour,secret,night", [
    (23, None, True), (2, 0o644, True), (8, 0o600, True), (14, None, False)],
    ids=["23h-no-secret", "02h-secret-644", "08h-secret-600", "14h-no-secret"])
def test_a_dry_run_needs_no_secret_and_rehearses_at_night(tmp_path, call, body, owner, hour,
                                                         secret, night):
    """A follow-up to the review of #637: a dry run sends nothing, so neither the
    night rule nor a missing or refused secret stops it.  Its plan names
    each of the two a live call sent now would be refused for."""
    system, tap = FakeSystem(now=at_local(hour, 0)), FakeTap()
    service = build_service(tmp_path, system=system, tap=tap)
    disco(system, service, owner=owner, switch=3)
    path = service.config["switch_token_file"]
    if secret is not None:
        secret_file(service, "correct-horse-battery-staple\n", mode=secret)
    write_testing(service)
    answer = verbs.handle(service, ctx(dry=True), call, body)
    assert answer["dry_run"] is True
    expected = [NIGHT_SENTENCE] if night else []
    if secret is None:
        expected.append(f"there is no shared secret in {path}, and Disco Lights refuses a "
                        "stand-down or a come-back without it")
    elif secret == 0o644:
        expected.append(f"the shared secret in {path} is not used: other accounts may open it "
                        "(mode 644); it must be mode 600")
    assert answer["would"]["live_would_be_refused"] == expected
    assert "correct-horse-battery-staple" not in json.dumps(answer)
    assert posts(system) == [] and tap.asked == [] and system.commands == []
    assert not os.path.exists(service.config["channel_status"])
    assert os.listdir(os.path.join(service.config["state_dir"], "runs")) == []


# ---------------------------------------------------------------- live, through the door

@pytest.fixture
def door(tmp_path, monkeypatch):
    """The service on a free loopback port, answering as `infinitary`, so the
    request log the server writes is part of what is searched."""
    system = FakeSystem(now=at_local(14, 0))
    service = build_service(tmp_path, system=system, port=0)
    monkeypatch.setattr(server, "peer_user", lambda *args, **kwargs: "infinitary")
    monkeypatch.setattr(peer, "peer_user", lambda *args, **kwargs: "infinitary")
    running = server.Server(service)
    thread = threading.Thread(target=running.serve_forever, daemon=True)
    thread.start()
    yield running
    running.shutdown()
    running.server_close()


def ask(door, payload):
    request = urllib.request.Request(
        f"http://127.0.0.1:{door.server_port}/v1", data=json.dumps(payload).encode(),
        method="POST", headers={"Content-Type": "application/json", "X-Spectra-Service": "1"})
    with urllib.request.urlopen(request, timeout=30) as answer:
        return json.loads(answer.read().decode())


def test_stand_down_then_come_back_send_the_bearer_and_write_it_nowhere(door, tmp_path):
    """The bearer goes on both calls and appears in no log, record,
    announcement or answer; come-back's report on the strips is passed
    through as Disco Lights gave it."""
    service, system = door.service, door.service.system
    base = service.config["spectra_url"]
    # Plain words, which no shape check hides: only the service's own
    # handling of this value keeps it out of the files searched below.
    token = with_token(service, "correct-horse-battery-staple")
    write_testing(service)

    disco(system, service, owner="spectra", switch=3)
    system.answer("POST", base + STAND_DOWN, 200, stood_down_answer(4))
    down = ask(door, {"action": "stand_down", "task": "SPEC-12", "switch": 4})
    assert down["status"] == "done" and down["stood_down"] is True and down["verified"] is True
    assert down["report"] == stood_down_answer(4)["report"]

    disco(system, service, owner="engine", switch=4)
    system.answer("POST", base + COME_BACK, 200, came_back_answer(4))
    back = ask(door, {"action": "come_back", "task": "SPEC-12", "switch": 4,
                      "other_side_stopped": True})
    assert back["status"] == "done" and back["came_back"] is True
    assert back["answer"] == came_back_answer(4)
    assert back["strips"] == strips_report()["strips"]
    assert back["strip_warning"] == strips_report()["strip_warning"]

    assert posts(system) == [
        (base + STAND_DOWN, {"switch": 4}, {"Authorization": f"Bearer {token}"}),
        (base + COME_BACK, {"switch": 4, "other_side_stopped": True, "wait": True},
         {"Authorization": f"Bearer {token}"})]
    channel = open(service.config["channel_status"]).read()
    # A follow-up to the review of #637: the come-back closes the action in his
    # room that the stand-down opened, as `room release` closes its own.
    assert [line.split(":")[0] for line in channel.splitlines()] == [
        "BEFORE", "START", "END", "BEFORE", "START", "END", "RELEASE"]
    assert strips_report()["strip_warning"] in channel.splitlines()[-2]
    assert channel.splitlines()[-1] == (
        "RELEASE: [spectra service] SPEC-12 the room is back with Disco Lights")
    run = service.records.load_run(down["run"])
    assert run["undo"] == {"action": "come_back", "switch": 4, "other_side_stopped": True}
    steps = [json.loads(line) for line in
             open(os.path.join(service.config["public_dir"], "steps.log")).read().splitlines()]
    assert [(step["step"], step["switch"], step["result"]) for step in steps] == [
        ("stand down 4", "open", "done"), ("come back 4", "open", "done")]

    written = [path for path in files_under(service.config["state_dir"],
                                            service.config["public_dir"],
                                            service.config["channel_status"])
               if path != service.config["switch_token_file"]]
    assert any(path.endswith("requests.log") for path in written)
    assert any(path.endswith("last-stand-down.json") for path in written)
    for path in written:
        assert token not in open(path, errors="replace").read(), path
    assert token not in json.dumps(down) and token not in json.dumps(back)


def test_a_dry_run_at_night_with_no_secret_is_answered_as_a_dry_run(door):
    """A follow-up to the review of #637: where the answer and its request line
    said the night rule or the missing secret, both now say dry run."""
    service, system = door.service, door.service.system
    system.clock = at_local(23, 0)
    write_testing(service)
    disco(system, service, owner="spectra", switch=3)
    answer = ask(door, {"action": "stand_down", "task": "SPEC-12", "switch": 4, "dry_run": True})
    assert answer["ok"] is True and answer["status"] == "done" and answer["dry_run"] is True
    assert "message" not in answer
    logged = open(os.path.join(service.config["public_dir"], "requests.log")).read()
    assert logged.splitlines()[-1].endswith(" -> dry run")
    assert posts(system) == []


def test_the_secret_is_hidden_by_value_even_when_it_does_not_look_like_one(tmp_path):
    """A secret made of plain words passes every shape check, so only its
    value can hide it when an answer carries it back."""
    system = FakeSystem(now=at_local(14, 0))
    service = build_service(tmp_path, system=system)
    disco(system, service, owner="engine", switch=3)
    token = with_token(service, "correct-horse-battery-staple")
    write_testing(service)
    answer = came_back_answer(3)
    answer["strip_warning"] = f"the caller sent Bearer {token}"
    system.answer("POST", service.config["spectra_url"] + COME_BACK, 200, answer)
    back = verbs.handle(service, ctx(), "come_back", {"switch": 3, "other_side_stopped": True})
    assert token not in json.dumps(back)
    assert token not in open(service.config["channel_status"]).read()
    assert back["strip_warning"] == "the caller sent Bearer [hidden]"


def test_a_stand_down_left_part_open_is_done_but_not_verified(tmp_path):
    system = FakeSystem(now=at_local(14, 0))
    service = build_service(tmp_path, system=system)
    disco(system, service, owner="spectra", switch=3)
    with_token(service)
    write_testing(service)
    system.answer("POST", service.config["spectra_url"] + STAND_DOWN, 207,
                  stood_down_answer(4, ok=False))
    answer = verbs.handle(service, ctx(), "stand_down", {"switch": 4})
    assert answer["stood_down"] is True and answer["verified"] is False
    assert "left open" in open(service.config["channel_status"]).read().splitlines()[-1]


@pytest.mark.parametrize("call,body,owner,path", [
    ("stand_down", {"switch": 4}, "spectra", STAND_DOWN),
    ("come_back", {"switch": 3, "other_side_stopped": True}, "engine", COME_BACK)])
def test_no_answer_from_disco_lights_is_a_failure_that_says_what_to_read(tmp_path, call, body,
                                                                        owner, path):
    system = FakeSystem(now=at_local(14, 0))
    service = build_service(tmp_path, system=system)
    disco(system, service, owner=owner, switch=3)
    with_token(service)
    write_testing(service)
    system.answer("POST", service.config["spectra_url"] + path, 0, "TimeoutError")
    with pytest.raises(Failed, match="switch_state"):
        verbs.handle(service, ctx(), call, body)


def test_a_come_back_disco_lights_refuses_is_refused_with_its_reason(tmp_path):
    """The take's own refusal carries the report on the strips too, and the
    refusal passes its warning on."""
    system = FakeSystem(now=at_local(14, 0))
    service = build_service(tmp_path, system=system)
    disco(system, service, owner="engine", switch=3)
    with_token(service)
    write_testing(service)
    system.answer("POST", service.config["spectra_url"] + COME_BACK, 409,
                  {"result": "refused-other-engine-writing",
                   "error": "a Hue area is still streaming", **strips_report()})
    message = refused(service, "come_back", {"switch": 3, "other_side_stopped": True},
                      "409.*still streaming")
    assert "porch-rail still looks written" in message
    channel = open(service.config["channel_status"]).read()
    assert "refused or failed (409)" in channel.splitlines()[-1]


def test_a_come_back_refused_before_the_take_says_nothing_of_the_strips(tmp_path):
    """Disco Lights reads the strips only on its way to the take; a refusal
    before it carries no report, and the refusal invents none."""
    system = FakeSystem(now=at_local(14, 0))
    service = build_service(tmp_path, system=system)
    disco(system, service, owner="engine", switch=3)
    with_token(service)
    write_testing(service)
    system.answer("POST", service.config["spectra_url"] + COME_BACK, 409,
                  {"detail": "nothing to come back from: the owner is spectra"})
    message = refused(service, "come_back", {"switch": 3, "other_side_stopped": True},
                      "409.*nothing to come back from")
    assert "strips" not in message


@pytest.mark.parametrize("code,answer", [
    (409, {"detail": "nothing to come back from: the owner is spectra"}),
    (0, "TimeoutError"),
    (500, {"detail": "Internal Server Error"})])
def test_a_come_back_that_did_not_land_writes_no_release(tmp_path, code, answer):
    """A follow-up to the review of #637: RELEASE says the room is back, so a
    come-back Disco Lights refused or never answered leaves the action the
    stand-down opened still open."""
    system = FakeSystem(now=at_local(14, 0))
    service = build_service(tmp_path, system=system)
    disco(system, service, owner="engine", switch=3)
    with_token(service)
    write_testing(service)
    system.answer("POST", service.config["spectra_url"] + COME_BACK, code, answer)
    with pytest.raises(Refused):
        verbs.handle(service, ctx(), "come_back", {"switch": 3, "other_side_stopped": True})
    channel = open(service.config["channel_status"]).read()
    assert [line.split(":")[0] for line in channel.splitlines()] == ["BEFORE", "START", "END"]


# ---------------------------------------------------------------- the export

def store_settings(repo):
    """A storage folder shaped like his: the LedFX config Disco Lights runs
    on, with a Hue bridge signed in for two entertainment areas and a Home
    Assistant integration, and the four stores written through their own
    models.  Returns the sign-in values and ids planted in it."""
    planted = {
        "username": secrets.token_urlsafe(30)[:40],
        "clientkey": secrets.token_hex(16).upper(),
        "hue_application_id": str(uuid.uuid4()),
        "ha_token": "eyJ" + secrets.token_urlsafe(24) + "." + secrets.token_urlsafe(48)
                    + "." + secrets.token_urlsafe(32),
    }
    areas = {"music-group-hue": str(uuid.uuid4()), "dining-hue": str(uuid.uuid4())}
    devices = [
        {"id": "crystal-mapper", "type": "wled", "config": {
            "name": "crystal-mapper", "ip_address": "192.0.2.21", "pixel_count": 977,
            "refresh_rate": 62, "sync_mode": "DDP", "timeout": 1, "icon_name": "wled",
            "center_offset": 0, "create_segments": False, "rgbw_led": False}},
        {"id": "porch-rail", "type": "wled", "config": {
            "name": "porch-rail", "ip_address": "192.0.2.5", "pixel_count": 300,
            "refresh_rate": 62, "sync_mode": "DDP", "timeout": 1, "icon_name": "wled",
            "center_offset": 0, "create_segments": False, "rgbw_led": False}}]
    for device_id, area in areas.items():
        devices.append({"id": device_id, "type": "hue", "config": {
            "name": device_id, "ip_address": "192.0.2.2", "group_name": device_id,
            "udp_port": 2100, "username": planted["username"],
            "clientkey": planted["clientkey"],
            "hue_application_id": planted["hue_application_id"],
            "entertainment_id": area, "pixel_count": 17, "refresh_rate": 30}})
    virtuals = [{"id": d["id"], "is_device": d["id"], "auto_generated": False,
                 "config": {"name": d["id"], "mapping": "span"},
                 "segments": [[d["id"], 0, d["config"]["pixel_count"] - 1, False]],
                 "effect": {"type": "melt", "config": {"speed": 0.4}}} for d in devices]
    storage = os.path.join(repo, "storage")
    os.makedirs(os.path.join(storage, "spectra", "fx-live"), exist_ok=True)

    def save(relative, data):
        with open(os.path.join(storage, relative), "w") as file:
            json.dump(data, file, indent=2)

    save("spectra/fx-live/config.json", {
        "configuration_version": CONFIGURATION_VERSION, "devices": devices,
        "virtuals": virtuals,
        "integrations": [{"id": "home-assistant", "type": "hass",
                          "config": {"host": "192.0.2.16", "token": planted["ha_token"]}}]})
    save("spectra/device_settings.json", {"devices": {
        "crystal-mapper": json.loads(DeviceSettings(timing_offset_ms=-40).model_dump_json()),
        "music-group-hue": json.loads(DeviceSettings(timing_offset_ms=85).model_dump_json())}})
    lights = DeviceCategory(name="Lights")
    singles = DeviceCategory(name="Singles", parent_id=lights.id, role="ambient",
                             virtuals=["music-group-hue", "dining-hue"], effects=["pulse"])
    strips = DeviceCategory(name="Strips", parent_id=lights.id, virtuals=["porch-rail"],
                            effects=["melt"])
    save("device_categories.json", {c.id: c.model_dump() for c in (lights, singles, strips)})
    scene, card = str(uuid.uuid4()), str(uuid.uuid4())
    standard = HouseMode(
        name="Standard", ha_aliases=["Daytime", "Party"],
        scenes=[ScenePick(scene_id=scene)], color_sets=[ColorPick(card_id=card)],
        fixtures=[FixtureHook(target=HouseTarget(kind="category", id="Strips"), level=100.0)],
        hue=[HueLook(area="music-group-hue", kelvin=2700, brightness=80.0)],
        # A token pasted into a note by hand, which only its shape can find.
        notes=f"ha check used {planted['ha_token']} once")
    save("spectra/house_modes.json", HouseLibrary(
        modes=[standard], settings=HouseSettings(hue_excluded_lights=["Hue bedside"])).model_dump())
    winter = Season(name="Winter", auto=True, windows=[SeasonWindow(
        start=DateAnchor(month=12, day=1), end=DateAnchor(month=2, day=28))],
        modes={"Standard": ModeOverlay(scenes=[ScenePick(scene_id=scene)])})
    save("spectra/seasons.json", SeasonLibrary(seasons=[winter]).model_dump())
    bulbs = {str(uuid.uuid4()): "Table lamp", str(uuid.uuid4()): "Shelf strip"}
    # As `scripts/seed_hue_scope.py` writes it, where `fx/hue_scope.py` reads it.
    save(HUE_SCOPE_IN_STORAGE,
         {"lights": bulbs, "excluded": {str(uuid.uuid4()): "Hall lamp"},
          "written_at": "2026-12-01T10:00:00-0500", "source": "scripts/seed_hue_scope.py (read from the bridges)"})
    return planted, {"bulbs": bulbs, "areas": areas, "scene": scene, "card": card,
                     "categories": {c.name: c.id for c in (lights, singles, strips)},
                     "mode": standard.id, "season": winter.id}


SIGN_IN_NAMES = ("username", "clientkey", "hue_application_id", "token")


def named(value, names, at=""):
    """(path, value) for every key in `names`, anywhere in `value`."""
    if isinstance(value, dict):
        for key, item in value.items():
            if key in names:
                yield f"{at}/{key}", item
            yield from named(item, names, f"{at}/{key}")
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from named(item, names, f"{at}/{index}")


def test_the_export_holds_no_sign_in_key_or_token_by_name_or_by_value(tmp_path):
    """Plan: the export of a realistic settings fixture contains no sign-in,
    key or token, checked by name and by value."""
    service = build_service(tmp_path)
    planted, _ids = store_settings(service.config["repo"])
    answer = verbs.handle(service, ctx(), "switch_export", {})
    found = list(named(answer, SIGN_IN_NAMES))
    assert len(found) == 6                        # three sign-in values on each Hue area
    assert {value for _path, value in found} == {"[hidden]"}
    text = json.dumps(answer).lower()
    for name, value in planted.items():
        assert value.lower() not in text, name
    light = answer["export"]["light_settings"]
    assert "/devices/2/config/clientkey" in light["hidden"]
    assert "integrations" not in light["data"]


def test_the_export_keeps_what_the_copy_step_needs(tmp_path):
    service = build_service(tmp_path)
    _planted, ids = store_settings(service.config["repo"])
    answer = verbs.handle(service, ctx(), "switch_export", {})
    assert answer["complete"] is True and answer["absent"] == [] and answer["unreadable"] == []
    export = answer["export"]
    hue = {d["id"]: d["config"] for d in export["light_settings"]["data"]["devices"]}
    assert hue["music-group-hue"]["entertainment_id"] == ids["areas"]["music-group-hue"]
    assert hue["crystal-mapper"]["ip_address"] == "192.0.2.21"
    assert export["light_settings"]["data"]["virtuals"][1]["segments"] == [
        ["porch-rail", 0, 299, False]]
    assert export["delays"]["data"]["devices"]["crystal-mapper"]["timing_offset_ms"] == -40
    roles = export["roles"]["data"]
    singles = roles[ids["categories"]["Singles"]]
    assert singles["id"] == ids["categories"]["Singles"]
    assert singles["parent_id"] == ids["categories"]["Lights"] and singles["role"] == "ambient"
    mode = export["house_modes"]["data"]["modes"][0]
    assert mode["id"] == ids["mode"] and mode["name"] == "Standard"
    assert mode["scenes"][0]["scene_id"] == ids["scene"]
    assert mode["color_sets"][0]["card_id"] == ids["card"]
    assert mode["hue"][0]["area"] == "music-group-hue"
    assert export["house_modes"]["data"]["settings"]["hue_excluded_lights"] == ["Hue bedside"]
    season = export["seasons"]["data"]["seasons"][0]
    assert season["id"] == ids["season"]
    assert season["modes"]["Standard"]["scenes"][0]["scene_id"] == ids["scene"]
    # Intent: the engine refuses every Hue area without the allowed bulbs.
    assert export["hue_allowed"]["data"] == {"lights": ids["bulbs"]}
    assert export["hue_allowed"]["hidden"] == []


def test_the_export_answers_with_the_master_switch_off(tmp_path):
    """Plan: the export is a read."""
    service = build_service(tmp_path, ha=FakeHA({conf.CREW_ACCESS: "off"}))
    store_settings(service.config["repo"])
    assert verbs.handle(service, ctx(), "switch_export", {})["complete"] is True


def test_a_source_that_is_missing_or_unreadable_is_named_never_empty(tmp_path):
    service = build_service(tmp_path)
    store_settings(service.config["repo"])
    storage = os.path.join(service.config["repo"], "storage")
    os.unlink(os.path.join(storage, "spectra", "device_settings.json"))
    os.unlink(os.path.join(storage, "spectra", "hue_scope.json"))
    with open(os.path.join(storage, "spectra", "seasons.json"), "w") as file:
        file.write('{"seasons": [')
    answer = verbs.handle(service, ctx(), "switch_export", {})
    assert answer["complete"] is False
    assert answer["absent"] == ["delays", "hue_allowed"] and answer["unreadable"] == ["seasons"]
    assert answer["export"]["delays"]["present"] is False
    assert "cannot be read" in answer["export"]["seasons"]["error"]


def test_a_source_too_large_to_read_whole_is_unreadable_not_cut(tmp_path, monkeypatch):
    service = build_service(tmp_path)
    store_settings(service.config["repo"])
    monkeypatch.setattr(conf, "EXPORT_MOST", 200)
    answer = verbs.handle(service, ctx(), "switch_export", {})
    assert "light_settings" in answer["unreadable"]
    assert "larger than 200 bytes" in answer["export"]["light_settings"]["error"]


# ------------------------------------------------- the yes asked before anything stops
#
# Javi's answer on the switch back: "Ask your phone first; the new engine keeps
# drawing until you tap".  The calls and their answers are the switch's own page,
# docs/switch-service-calls.md in the repository that holds the switch.  What one
# Allow covers is his ruling on phone questions, "Once per change: one Allow covers
# everything the question lists": the switch back, that order once more if it
# fails, one stand-down giving the lights back to the new engine, and that
# stand-down once more if a sender stays open.  Only an Allow tapped on the phone
# is a yes to keep.

ASK = {"switch": 7}
ORDER = {"switch": 7, "other_side_stopped": True}


def engine_holds(tmp_path, testing="closed", tap=None, hour=14):
    """The settled week: the engine holds the lights at 7 and testing is closed."""
    system, tap = FakeSystem(now=at_local(hour, 0)), tap or FakeTap()
    service = build_service(tmp_path, system=system, tap=tap)
    disco(system, service, owner=light_ownership.ENGINE, switch=7)
    with_token(service)
    write_testing(service, state=testing)
    system.answer("POST", service.config["spectra_url"] + COME_BACK, 200, came_back_answer(7))
    system.answer("POST", service.config["spectra_url"] + STAND_DOWN, 200, stood_down_answer(8))
    return system, service, tap


def fail_come_back(system, service, code=500):
    system.answer("POST", service.config["spectra_url"] + COME_BACK, code, {"detail": "it broke"})


def order(service, call, switch):
    body = {"switch": switch, "other_side_stopped": True} if call == "come_back" else {"switch": switch}
    return verbs.handle(service, ctx(), call, body)


def sent(system):
    return [url.rsplit("/", 1)[-1] for url, _body, _head in posts(system)]


def asked_again(service, system, tap, call, switch):
    """The call reaches his phone, and with no answer there sends nothing."""
    before, asked, tap.allow = sent(system), len(tap.asked), False
    with pytest.raises(Waiting, match="nobody answered"):
        order(service, call, switch)
    assert sent(system) == before and len(tap.asked) == asked + 1


def said_yes(tmp_path):
    """The yes given at the phone, which then gives no other."""
    system, service, tap = engine_holds(tmp_path)
    verbs.handle(service, ctx(), "come_back_ask", ASK)
    tap.allow = False
    return system, service, tap


def test_status_says_the_yes_can_be_asked_first(tmp_path):
    service = build_service(tmp_path)
    assert verbs.handle(service, ctx(), "status", {})["come_back_ask"] is True


def test_the_ask_puts_the_come_back_to_his_phone_and_sends_nothing(tmp_path):
    system, service, tap = engine_holds(tmp_path)
    given = verbs.handle(service, ctx(), "come_back_ask", ASK)
    assert given == {"asked": "come_back", "switch": 7, "how": "tapped", "kept_for_s": 300}
    (_step, words), = tap.asked
    assert "switch 7" in words and "goes on drawing until you answer" in words
    for listed in ("For 5 minutes, Allow covers four things", "(1) the switch back",
                   "(2) the same order once more, if it fails",
                   "(3) one order giving the lights back to the new engine, whether or not the "
                   "switch back went through",
                   "(4) that order once more, if a sender stays open"):
        assert listed in words
    assert posts(system) == []
    assert not os.path.exists(service.config["channel_status"])


def test_the_come_back_after_the_yes_goes_without_asking_again(tmp_path):
    system, service, tap = engine_holds(tmp_path)
    verbs.handle(service, ctx(), "come_back_ask", ASK)
    tap.allow = False                # a second question would get no answer
    system.sleep(299)                # inside the 300 s the switch's page asks for
    assert verbs.handle(service, ctx(), "come_back", ORDER)["came_back"] is True
    assert len(tap.asked) == 1 and len(posts(system)) == 1


def test_the_yes_asked_first_is_the_step_the_come_back_would_ask_for(tmp_path):
    """His testing panel and phone record know one step, asked early or late."""
    _system, service, tap = engine_holds(tmp_path)
    verbs.handle(service, ctx(), "come_back_ask", ASK)
    service.kept.drop()
    verbs.handle(service, ctx(), "come_back", ORDER)
    assert tap.asked[0][0] == tap.asked[1][0]


def test_an_open_testing_switch_keeps_no_yes_for_after_it_closes(tmp_path):
    """Nobody was asked, so once it has closed every order the question lists asks."""
    system, service, tap = engine_holds(tmp_path, testing="open", tap=FakeTap(allow=False))
    given = verbs.handle(service, ctx(), "come_back_ask", ASK)
    assert given == {"asked": "come_back", "switch": 7, "how": "testing open", "kept_for_s": 0}
    assert tap.asked == []
    write_testing(service, state="closed")
    asked_again(service, system, tap, "come_back", 7)
    asked_again(service, system, tap, "stand_down", 8)
    assert posts(system) == []


def test_the_yes_clock_is_boot_time_so_a_suspend_counts(monkeypatch):
    """time.monotonic() leaves out a suspend; the boot clock counts it."""
    monkeypatch.setattr(time, "clock_gettime", {time.CLOCK_BOOTTIME: 900.0}.__getitem__)
    assert System().monotonic() == 900.0


def test_an_expired_yes_sends_no_order(tmp_path):
    system, service, tap = engine_holds(tmp_path)
    verbs.handle(service, ctx(), "come_back_ask", ASK)
    system.sleep(300)
    tap.allow = False
    with pytest.raises(Waiting, match="nobody answered"):
        verbs.handle(service, ctx(), "come_back", ORDER)
    assert posts(system) == [] and len(tap.asked) == 2


def test_a_wall_clock_set_back_does_not_lengthen_a_yes(tmp_path):
    system, service, tap = engine_holds(tmp_path)
    verbs.handle(service, ctx(), "come_back_ask", ASK)
    system.sleep(400)
    system.clock -= 400
    tap.allow = False
    with pytest.raises(Waiting):
        verbs.handle(service, ctx(), "come_back", ORDER)
    assert posts(system) == []


@pytest.mark.parametrize("code", [500, 0])
def test_a_failed_switch_back_is_sent_once_more_and_no_more(tmp_path, code):
    """Refused by Disco Lights, or not answered at all."""
    system, service, tap = said_yes(tmp_path)
    fail_come_back(system, service, code)
    for _ in range(2):
        with pytest.raises(Failed):
            order(service, "come_back", 7)
    assert sent(system) == ["come-back", "come-back"] and len(tap.asked) == 1
    asked_again(service, system, tap, "come_back", 7)


@pytest.mark.parametrize("testing", ["closed", "open"])
def test_a_switch_back_that_landed_is_not_sent_again_on_the_same_yes(tmp_path, testing):
    """The second come-back finds the record naming the engine again, as when
    Disco Lights answered and the record did not keep it."""
    system, service, tap = said_yes(tmp_path)
    write_testing(service, state=testing)      # as it stands at the order
    order(service, "come_back", 7)
    write_testing(service, state="closed")
    asked_again(service, system, tap, "come_back", 7)


def test_the_undo_goes_after_a_failed_switch_back_and_only_once(tmp_path):
    system, service, tap = said_yes(tmp_path)
    fail_come_back(system, service)
    with pytest.raises(Failed):
        order(service, "come_back", 7)
    assert order(service, "stand_down", 8)["stood_down"] is True
    assert sent(system) == ["come-back", "stand-down"] and len(tap.asked) == 1
    disco(system, service, owner=light_ownership.ENGINE, switch=8)
    asked_again(service, system, tap, "stand_down", 8)


def test_the_undo_goes_after_a_switch_back_that_landed(tmp_path):
    system, service, tap = said_yes(tmp_path)
    order(service, "come_back", 7)
    disco(system, service, owner="spectra", switch=7)
    order(service, "stand_down", 8)
    assert sent(system) == ["come-back", "stand-down"] and len(tap.asked) == 1


def test_the_undo_goes_when_the_switch_back_was_never_sent(tmp_path):
    """The switch sends it when it cannot prove the engine stopped."""
    system, service, tap = said_yes(tmp_path)
    order(service, "stand_down", 8)
    assert sent(system) == ["stand-down"] and len(tap.asked) == 1


def test_an_undo_disco_lights_refused_is_not_sent_again_on_the_same_yes(tmp_path):
    system, service, tap = said_yes(tmp_path)
    system.answer("POST", service.config["spectra_url"] + STAND_DOWN, 500, {"detail": "it broke"})
    with pytest.raises(Failed):
        order(service, "stand_down", 8)
    asked_again(service, system, tap, "stand_down", 8)


def undo_leaving_a_sender_open(system, service):
    """The undo lands and Disco Lights reports a strip it could not close."""
    system.answer("POST", service.config["spectra_url"] + STAND_DOWN, 207,
                  stood_down_answer(8, ok=False))
    assert order(service, "stand_down", 8)["verified"] is False
    disco(system, service, owner=light_ownership.ENGINE, switch=8)


def test_an_undo_that_left_a_sender_open_is_sent_once_more_and_no_third_time(tmp_path):
    system, service, tap = said_yes(tmp_path)
    undo_leaving_a_sender_open(system, service)
    assert order(service, "stand_down", 8)["verified"] is False
    assert sent(system) == ["stand-down", "stand-down"] and len(tap.asked) == 1
    asked_again(service, system, tap, "stand_down", 8)


def test_the_repeat_of_the_undo_ends_with_the_same_300_seconds(tmp_path):
    system, service, tap = said_yes(tmp_path)
    system.sleep(200)
    undo_leaving_a_sender_open(system, service)
    system.sleep(100)
    asked_again(service, system, tap, "stand_down", 8)


def test_once_the_undo_has_landed_only_its_repeat_is_left(tmp_path):
    system, service, tap = said_yes(tmp_path)
    undo_leaving_a_sender_open(system, service)
    disco(system, service, owner=light_ownership.ENGINE, switch=7)
    asked_again(service, system, tap, "come_back", 7)


@pytest.mark.parametrize("switch", [7, 9])
def test_an_undo_at_another_counter_is_not_covered(tmp_path, switch):
    system, service, tap = said_yes(tmp_path)
    asked_again(service, system, tap, "stand_down", switch)


@pytest.mark.parametrize("call,switch", [("come_back", 7), ("stand_down", 8)])
def test_no_part_outlasts_the_300_seconds_of_the_yes(tmp_path, call, switch):
    """Counted from the yes: a failed first order does not start them again."""
    system, service, tap = said_yes(tmp_path)
    fail_come_back(system, service)
    system.sleep(200)
    with pytest.raises(Failed):
        order(service, "come_back", 7)
    system.sleep(100)
    asked_again(service, system, tap, call, switch)


def test_a_yes_tapped_at_the_order_itself_covers_that_order_only(tmp_path):
    """Its question lists nothing else."""
    system, service, tap = engine_holds(tmp_path)
    fail_come_back(system, service)
    with pytest.raises(Failed):
        order(service, "come_back", 7)
    asked_again(service, system, tap, "come_back", 7)
    asked_again(service, system, tap, "stand_down", 8)


def test_a_changed_counter_is_a_step_nobody_said_yes_to(tmp_path):
    system, service, tap = engine_holds(tmp_path)
    verbs.handle(service, ctx(), "come_back_ask", ASK)
    disco(system, service, owner=light_ownership.ENGINE, switch=8)
    tap.allow = False
    with pytest.raises(Waiting, match="nobody answered"):
        verbs.handle(service, ctx(), "come_back", {"switch": 8, "other_side_stopped": True})
    refused(service, "come_back", ORDER, "counter 8, not 7")
    assert posts(system) == [] and len(tap.asked) == 2


@pytest.mark.parametrize("user,task", [("infinitary", "SPEC-13"), ("javi", "SPEC-12")])
def test_another_task_or_account_does_not_inherit_the_yes(tmp_path, user, task):
    system, service, tap = engine_holds(tmp_path)
    verbs.handle(service, ctx(), "come_back_ask", ASK)
    tap.allow = False
    with pytest.raises(Waiting):
        verbs.handle(service, Context(user, task), "come_back", ORDER)
    assert posts(system) == []


@pytest.mark.parametrize("answer,match", [(False, "nobody answered"), ("refuse", "refused on the phone")])
def test_no_yes_keeps_nothing_and_sends_no_order(tmp_path, answer, match):
    system, service, tap = engine_holds(tmp_path, tap=FakeTap(allow=answer))
    with pytest.raises(Refused, match=match):
        verbs.handle(service, ctx(), "come_back_ask", ASK)
    with pytest.raises(Refused, match=match):
        verbs.handle(service, ctx(), "come_back", ORDER)
    assert posts(system) == [] and len(tap.asked) == 2


def test_a_new_question_that_gets_no_yes_drops_the_older_one(tmp_path):
    system, service, tap = engine_holds(tmp_path)
    verbs.handle(service, ctx(), "come_back_ask", ASK)
    tap.allow = "refuse"
    for call, body in (("come_back_ask", ASK), ("come_back", ORDER)):
        with pytest.raises(Refused, match="refused on the phone"):
            verbs.handle(service, ctx(), call, body)
    assert posts(system) == []


def test_a_stand_down_that_goes_through_drops_the_yes(tmp_path):
    system, service, tap = said_yes(tmp_path)
    write_testing(service, state="open")       # lets through a stand-down the yes does not list
    verbs.handle(service, ctx(), "stand_down", {"switch": 7})
    write_testing(service, state="closed")
    with pytest.raises(Waiting):
        verbs.handle(service, ctx(), "come_back", ORDER)
    assert [url.rsplit("/", 1)[-1] for url, _body, _head in posts(system)] == ["stand-down"]


def test_a_come_back_that_found_another_run_under_way_keeps_its_yes(tmp_path):
    system, service, tap = engine_holds(tmp_path)
    verbs.handle(service, ctx(), "come_back_ask", ASK)
    tap.allow = False
    with service.only_one(), pytest.raises(Refused, match="another run is under way"):
        verbs.handle(service, ctx(), "come_back", ORDER)
    assert verbs.handle(service, ctx(), "come_back", ORDER)["came_back"] is True
    assert len(tap.asked) == 1


PARTS = [("come_back", 7, 0), ("come_back", 7, 1), ("stand_down", 8, 0)]


def one_part_left_to_send(tmp_path, call, failed):
    system, service, tap = said_yes(tmp_path)
    fail_come_back(system, service)
    for _ in range(failed):
        with pytest.raises(Failed):
            order(service, "come_back", 7)
    return system, service, tap


@pytest.mark.parametrize("sleeping", ["on", None])
@pytest.mark.parametrize("call,switch,failed", PARTS)
def test_a_kept_yes_moves_no_light_once_the_house_sleeps(tmp_path, call, switch, failed, sleeping):
    """The standing rule: no switch runs while the house sleeps."""
    system, service, _tap = one_part_left_to_send(tmp_path, call, failed)
    service.ha.states[conf.SLEEPING] = sleeping
    with pytest.raises(Waiting, match="phone is not asked"):
        order(service, call, switch)
    assert len(posts(system)) == failed


@pytest.mark.parametrize("call,switch,failed", PARTS)
def test_a_kept_yes_does_not_outlast_the_master_switch(tmp_path, call, switch, failed):
    system, service, _tap = one_part_left_to_send(tmp_path, call, failed)
    service.ha.states[conf.CREW_ACCESS] = "off"
    with pytest.raises(Off):
        order(service, call, switch)
    assert len(posts(system)) == failed


@pytest.mark.parametrize("switch_off,error", [
    ((conf.SLEEPING, "on"), Waiting), ((conf.CREW_ACCESS, "off"), Off)])
def test_the_repeat_of_the_undo_stops_for_a_sleeping_house_and_the_master_switch(tmp_path, switch_off, error):
    system, service, _tap = said_yes(tmp_path)
    undo_leaving_a_sender_open(system, service)
    service.ha.states.update([switch_off])
    with pytest.raises(error):
        order(service, "stand_down", 8)
    assert sent(system) == ["stand-down"]


@pytest.mark.parametrize("change,match", [
    ({"owner": "spectra"}, "nothing to come back from"),
    ({"switch": 8}, "counter 8, not 7"),
    ({"owner": light_ownership.HANDING_OVER, "handover": {"to": "spectra"}}, "handover"),
    ({"capturing": True}, "room capture is running"),
    ({"hour": 23}, "no switch between engines"),
    ({"no_secret": True}, "no shared secret")])
def test_the_ask_makes_every_check_of_a_live_come_back_before_the_phone(tmp_path, change, match):
    record = {"owner": light_ownership.ENGINE, "switch": 7, **change}
    system, service, tap = engine_holds(tmp_path, hour=record.pop("hour", 14))
    if record.pop("no_secret", False):
        os.unlink(service.config["switch_token_file"])
    disco(system, service, **record)
    refused(service, "come_back_ask", ASK, match)
    assert tap.asked == [] and posts(system) == []


@pytest.mark.parametrize("access,sleeping,error", [
    ("off", "off", Off), (None, "off", Off), ("on", "on", Waiting), ("on", None, Waiting)])
def test_the_ask_reaches_no_phone_with_the_crew_off_or_the_house_asleep(tmp_path, access, sleeping, error):
    system, service, tap = engine_holds(tmp_path)
    service.ha.states.update({conf.CREW_ACCESS: access, conf.SLEEPING: sleeping})
    with pytest.raises(error):
        verbs.handle(service, ctx(), "come_back_ask", ASK)
    assert tap.asked == [] and posts(system) == []


def test_a_dry_run_of_the_ask_asks_and_keeps_nothing(tmp_path):
    system, service, tap = engine_holds(tmp_path)
    plan = verbs.handle(service, ctx(dry=True), "come_back_ask", {**ASK, "dry_run": True})
    assert plan["dry_run"] is True and "asked" not in plan
    assert tap.asked == [] and posts(system) == [] and service.kept.held is None


def test_a_dry_run_of_the_ask_leaves_a_standing_yes_as_it_is(tmp_path):
    system, service, tap = engine_holds(tmp_path)
    verbs.handle(service, ctx(), "come_back_ask", ASK)
    held = service.kept.held
    assert held is not None
    service.kept.use(ctx(), come_back_step(7))      # one of the Allow's orders is spent
    assert held[3][come_back_step(7)] == 1
    budget = dict(held[3])
    verbs.handle(service, ctx(dry=True), "come_back_ask", {**ASK, "dry_run": True})
    assert service.kept.held is held
    assert held[3] == budget                        # a rehearsal does not top the budget back up


def test_a_service_in_dry_run_mode_gives_the_switch_no_yes(tmp_path):
    """The switch stops the engine on a done answer."""
    _system, service, tap = engine_holds(tmp_path)
    service.config["dry_run"] = True
    refused(service, "come_back_ask", ASK, "dry-run mode")
    assert tap.asked == [] and service.kept.held is None
