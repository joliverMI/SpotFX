"""A room take's deadline, against the real ownership record.

Intent, from the ask: a room take is released at its deadline; only a take
this service made is; a run that is really active adds ten minutes; and
anybody else's take is reported once and never touched.

The record is `fx/light_ownership.py`'s own, written to a file under
tmp_path, so the history the deadline is judged by is the one Spectra
writes.  Only the two routes' answers are typed here.
"""
import json
import types

import pytest

from fx import light_ownership
from ops.spectra_service import config as conf
from ops.spectra_service import take, verbs
from ops.spectra_service.errors import Context, Failed
from ops.spectra_service.system import Result
from spectra.config import pretake_settle_ms
from spectra.services import caller_identity, pretake_ping
from spectra.services.caller_identity import Caller
from tests.spectra_service_fakes import FakeHA, FakeSystem, build_service, write_testing

MINUTE = 60


class Spectra:
    """Spectra's ownership routes on a stand-in room, `released` to begin with."""

    def __init__(self, tmp_path, monkeypatch, **overrides):
        self.system = FakeSystem(now=1_800_039_600.0)
        monkeypatch.setattr(light_ownership, "OWNERSHIP_FILE", tmp_path / "ownership.json")
        monkeypatch.setattr(light_ownership, "time", types.SimpleNamespace(time=self.system.now))
        self.tmp_path, self.overrides = tmp_path, overrides
        self.release_answer = None
        self.service = self.start()
        write_testing(self.service, until_in=20 * 3600, checked_ago=0)
        light_ownership.release("the room starts out free")
        base = self.service.config["spectra_url"] + "/api"
        self.system.answer_with("GET", base + "/ownership", self.record)
        self.system.answer("GET", base + "/liveness", 200, {"state": "dark"})
        self.system.answer_with("POST", base + "/ownership/handover", self.handover)
        self.system.answer_with("POST", base + "/ownership/release", self.release)
        self.base = base

    def start(self):
        """The service, as a start of its unit makes it: same folders, no memory."""
        return build_service(self.tmp_path, system=self.system,
                             ha=FakeHA({conf.CREW_ACCESS: "on", conf.SLEEPING: "off"}),
                             **self.overrides)

    def record(self):
        return 200, light_ownership.load().to_json()

    def somebody_takes(self, request_id=None):
        handover = light_ownership.begin_handover("spectra", request_id=request_id)
        self.system.clock += 33
        light_ownership.mark_quiesced(handover.token)
        light_ownership.commit(handover.token)

    @property
    def asked_id(self):
        """The id that the service's last request for the room carried."""
        return [body["request_id"] for method, url, body in self.system.requests
                if method == "POST" and url.endswith("/handover")][-1]

    def our_take(self):
        """Spectra serves the service's request."""
        self.somebody_takes(self.asked_id)

    def handover(self):
        self.our_take()
        return 200, {"result": "committed", "to": "spectra", "record": self.record()[1]}

    def release(self):
        if self.release_answer:
            return self.release_answer
        light_ownership.release("owner panic release (API)")
        return 200, {"result": "released", "owner": "released"}

    def runs(self, path, body):
        self.system.answer("GET", self.base + path, 200, body)

    def take(self, minutes=20):
        return verbs.room(self.service, Context("infinitary", "SPEC-12"),
                          {"do": "take", "reason": "a check", "minutes": minutes})

    def later(self, minutes, service=None):
        """Let time pass, looking as often as the service's thread does."""
        for _ in range(int(minutes * MINUTE / take.CHECK)):
            self.system.clock += take.CHECK
            take.check(service or self.service)

    @property
    def owner(self):
        return light_ownership.load().owner

    @property
    def releases(self):
        return [url for method, url, _ in self.system.requests
                if method == "POST" and url.endswith("/release")]

    def said(self, event):
        try:
            lines = open(self.service.config["channel_status"]).read().splitlines()
        except FileNotFoundError:
            return []
        return [line for line in lines if line.startswith(event + ":")]


@pytest.fixture
def spectra(tmp_path, monkeypatch):
    return Spectra(tmp_path, monkeypatch)


def test_a_take_is_released_at_its_deadline_and_not_before(spectra):
    spectra.take(minutes=20)
    spectra.later(19.5)
    assert spectra.owner == "spectra" and spectra.releases == []
    spectra.later(1)
    assert spectra.owner == "released" and len(spectra.releases) == 1
    assert len(spectra.said("RELEASE")) == 1 and "SPEC-12" in spectra.said("RELEASE")[0]
    assert take.shown(spectra.service) is None


def test_the_deadline_asks_nobody(spectra):
    """Crew access off and the house asleep stop a take, never its release."""
    spectra.take(minutes=5)
    spectra.service.ha.states = {conf.CREW_ACCESS: "off", conf.SLEEPING: "on"}
    spectra.later(6)
    assert spectra.owner == "released"
    assert spectra.service.tap.asked == []


def test_a_restart_of_the_service_keeps_the_deadline(spectra):
    spectra.take(minutes=5)
    spectra.later(6, service=spectra.start())
    assert spectra.owner == "released"


def test_status_shows_the_take_and_its_deadline(spectra):
    spectra.take(minutes=5)
    shown = verbs.status(spectra.service, Context("infinitary", "SPEC-12"), {})["room_take"]
    assert (shown["task"], shown["minutes"]) == ("SPEC-12", 5)


@pytest.mark.parametrize("path,busy,idle", [
    ("/engine/status", {"night_run": {"active": True}}, {"night_run": {"active": False}}),
    ("/rooms/capture-queue", {"running": True}, {"running": False}),
    ("/test-session", {"testing": "yes", "sources": [
        {"key": "capture_run", "label": "mapping one room", "kind": "run"}]},
     {"testing": "no", "sources": []}),
])
def test_a_run_that_is_really_active_adds_ten_minutes_at_a_time(spectra, path, busy, idle):
    spectra.take(minutes=5)
    spectra.runs(path, busy)
    spectra.later(20)
    assert spectra.owner == "spectra" and spectra.releases == []
    assert len(spectra.said("NOTE")) == 2          # at 5 and at 15 minutes
    spectra.runs(path, idle)
    spectra.later(4)
    assert spectra.owner == "spectra"              # held until 25
    spectra.later(2)
    assert spectra.owner == "released"


def test_a_run_that_never_ends_adds_four_hours_at_most_and_is_then_reported(spectra):
    """Intent: the reviews of the deadline.  A run that is stuck must not
    hold the room for ever with a note every ten minutes, nor with one note
    that is easily missed."""
    spectra.take(minutes=5)
    spectra.runs("/engine/status", {"night_run": {"active": True}})
    spectra.later(12 * 60)
    assert spectra.owner == "spectra" and spectra.releases == []
    notes = spectra.said("NOTE")
    extended, after = notes[:24], notes[24:]
    assert all("is held until" in line for line in extended)
    assert len(after) == 8                         # 4:08 after the take, and every hour from there
    assert all("not released yet" in line and "a night run is active" in line and "`room release`" in line
               for line in after)
    steps = [json.loads(line) for line in open(spectra.tmp_path / "public" / "steps.log")]
    assert [step["result"] for step in steps if "deadline" in step["step"]] == ["failed: not released"] * 8
    spectra.runs("/engine/status", {"night_run": {"active": False}})
    spectra.later(1)
    assert spectra.owner == "released" and len(spectra.said("RELEASE")) == 1


def test_a_runs_label_stays_on_the_notes_one_line(spectra):
    """Intent: the review of the deadline.  The channel is read line by line."""
    spectra.take(minutes=5)
    spectra.runs("/test-session", {"testing": "yes", "sources": [
        {"key": "capture_run", "label": "mapping\none room", "kind": "run"}]})
    spectra.later(6)
    [note] = spectra.said("NOTE")
    assert "mapping one room" in note and "is held until" in note


def test_a_take_the_history_no_longer_shows_is_reported_and_left_alone(spectra):
    """Intent: the review of the deadline.  The record keeps its last fifty
    rows only, and whose hold it is stands in one of them."""
    spectra.take(minutes=5)
    record = light_ownership.load()
    rows, record.history = record.history, []
    light_ownership._save(record)
    spectra.later(30)
    assert spectra.owner == "spectra" and spectra.releases == []
    assert len(spectra.said("NOTE")) == 1 and "no longer shows" in spectra.said("NOTE")[0]
    record.history = rows
    light_ownership._save(record)
    spectra.later(1)
    assert spectra.owner == "released"


def test_a_declared_test_is_not_a_run(spectra):
    """A declaration outlives the work it names (spectra/services/test_session.py)."""
    spectra.take(minutes=5)
    spectra.runs("/test-session", {"testing": "yes", "sources": [
        {"key": "declared", "label": "an agent: live testing", "kind": "declared"}]})
    spectra.later(6)
    assert spectra.owner == "released"


def test_somebody_elses_take_is_reported_once_and_never_touched(spectra):
    spectra.somebody_takes()
    spectra.later(180)
    assert spectra.owner == "spectra" and spectra.releases == []
    assert len(spectra.said("NOTE")) == 1 and "did not make" in spectra.said("NOTE")[0]
    light_ownership.release("they gave it back")
    spectra.later(1)
    spectra.somebody_takes()
    spectra.later(1, service=spectra.start())
    assert len(spectra.said("NOTE")) == 2 and spectra.releases == []


def test_a_runs_own_take_is_reported_only_if_it_outlives_the_run(spectra):
    spectra.somebody_takes()
    spectra.runs("/engine/status", {"night_run": {"active": True}})
    spectra.later(30)
    assert spectra.said("NOTE") == []
    spectra.runs("/engine/status", {"night_run": {"active": False}})
    spectra.later(1)
    assert len(spectra.said("NOTE")) == 1


def test_a_room_taken_again_by_somebody_else_outlives_our_deadline(spectra):
    spectra.take(minutes=20)
    light_ownership.release("given back early, from Spectra's own page")
    spectra.somebody_takes()
    spectra.later(60)
    assert spectra.owner == "spectra" and spectra.releases == []


def test_a_take_that_changes_hands_during_the_last_look_is_left_alone(spectra):
    spectra.take(minutes=5)

    def answer():
        light_ownership.release("given back early, from Spectra's own page")
        spectra.somebody_takes()
        return 200, {"running": False}
    spectra.system.answer_with("GET", spectra.base + "/rooms/capture-queue", answer)
    spectra.system.clock += 6 * MINUTE
    take.check(spectra.service)
    assert spectra.owner == "spectra" and spectra.releases == []


def test_a_take_whose_answer_was_lost_is_still_released(spectra):
    """The runbook: a client that stops waiting is not a take that failed."""
    def lost():
        spectra.our_take()
        return 0, "TimeoutError"
    spectra.system.answer_with("POST", spectra.base + "/ownership/handover", lost)
    with pytest.raises(Failed, match="was not confirmed.*it is released at"):
        spectra.take(minutes=5)
    assert spectra.owner == "spectra"
    spectra.later(6)
    assert spectra.owner == "released"


def lost_half_way(spectra):
    """A take of ours whose answer is lost while the handover is under way."""
    begun = []

    def lost():
        begun.append(light_ownership.begin_handover("spectra", request_id=spectra.asked_id))
        return 0, "TimeoutError"
    spectra.system.answer_with("POST", spectra.base + "/ownership/handover", lost)
    with pytest.raises(Failed, match="was not confirmed"):
        spectra.take(minutes=5)
    spectra.later(1)
    return begun[0].token


def test_a_take_whose_answer_was_lost_half_way_is_still_released(spectra):
    token = lost_half_way(spectra)
    light_ownership.mark_quiesced(token)
    light_ownership.commit(token)
    spectra.later(6)
    assert spectra.owner == "released"


def test_a_take_that_was_given_up_half_way_never_claims_the_next_one(spectra):
    light_ownership.abort(lost_half_way(spectra), "a strip did not come up")
    spectra.somebody_takes()
    spectra.later(40)
    assert spectra.owner == "spectra" and spectra.releases == []


@pytest.mark.parametrize("answer,readable", [
    ((0, "ConnectionRefusedError"), True),
    ((0, "ConnectionRefusedError"), False),
    ((0, "TimeoutError"), False),
    ((500, {"detail": "Internal Server Error"}), True),
])
def test_a_take_that_left_no_trace_never_claims_the_next_one(spectra, answer, readable):
    """The review of the deadline: Spectra was down when the room was asked
    for, somebody else took it two minutes later, and their take was released
    at this one's deadline."""
    def asked_and_gone():
        if not readable:
            spectra.system.answer("GET", spectra.base + "/ownership", 0, "ConnectionRefusedError")
        return answer
    spectra.system.answer_with("POST", spectra.base + "/ownership/handover", asked_and_gone)
    with pytest.raises(Failed, match="nothing here releases it"):
        spectra.take(minutes=30)
    spectra.system.clock += 2 * MINUTE
    spectra.system.answer_with("GET", spectra.base + "/ownership", spectra.record)
    spectra.somebody_takes()
    spectra.later(40)
    assert spectra.owner == "spectra" and spectra.releases == []
    assert len(spectra.said("NOTE")) == 1 and "did not make" in spectra.said("NOTE")[0]


class Killed(BaseException):
    """The service's process ends here: nothing after it is run."""


def killed_at(spectra, monkeypatch, moment):
    """A take cut off when this is said, or at the request itself, and the
    service that is started after it."""
    def killed(*_):
        raise Killed
    if moment == "request":
        spectra.system.answer_with("POST", spectra.base + "/ownership/handover", killed)
    else:
        say = spectra.service.records.announce
        monkeypatch.setattr(spectra.service.records, "announce",
                            lambda context, event, words: killed() if event == moment
                            else say(context, event, words))
    with pytest.raises(Killed):
        spectra.take(minutes=30)
    return spectra.start()


@pytest.mark.parametrize("whose,seconds,owner", [
    ("ours", 25, "released"), ("ours", 170, "released"), ("ours", 190, "spectra"),
    ("somebody's", 1, "spectra"), ("somebody's", 25, "spectra"), ("somebody's", 170, "spectra"),
])
def test_a_service_that_died_while_asking_claims_only_its_own_take(spectra, monkeypatch, whose, seconds, owner):
    """Intent: the reviews of the deadline.  Nothing settled this attempt, so
    its id tells whose take it is, and `take.BEGAN_WITHIN` bounds that."""
    again = killed_at(spectra, monkeypatch, "request")
    spectra.system.clock += seconds
    spectra.our_take() if whose == "ours" else spectra.somebody_takes()
    spectra.later(40, service=again)
    assert spectra.owner == owner


def test_a_take_begins_within_the_time_it_can_be_claimed_in(monkeypatch):
    """Intent: the review of the deadline.  Spectra writes the beginning down
    after it looked the caller up, told Home Assistant and waited, as long as
    each is allowed to take, at the longest wait that can be set."""
    monkeypatch.setenv("SPECTRA_PRETAKE_SETTLE_MS", "3600000")
    longest = (caller_identity.AWAIT_BUDGET_S + pretake_ping.POOL_TIMEOUT_S + pretake_ping.CONNECT_TIMEOUT_S
               + pretake_ping.WRITE_TIMEOUT_S + pretake_ping.READ_TIMEOUT_S + pretake_settle_ms() / 1000)
    assert longest < take.BEGAN_WITHIN


@pytest.mark.parametrize("moment", ["BEFORE", "START"])
def test_a_service_that_died_before_it_asked_claims_nothing(spectra, monkeypatch, moment):
    """Intent: the review of the deadline.  The attempt is on file and Spectra
    was never asked, so a take that follows at once is somebody else's."""
    again = killed_at(spectra, monkeypatch, moment)
    spectra.system.clock += 2
    spectra.somebody_takes()
    spectra.later(2, service=again)
    assert len(spectra.said("NOTE")) == 1 and "did not make" in spectra.said("NOTE")[0]
    spectra.later(38, service=again)
    assert spectra.owner == "spectra" and spectra.releases == []


def test_a_take_nobody_settled_that_came_to_nothing_is_said_and_forgotten(spectra, monkeypatch):
    """Intent: the review of the deadline.  Its BEFORE line promised a release,
    and the service that would have written the end was gone."""
    again = killed_at(spectra, monkeypatch, "request")
    spectra.later(2.5, service=again)
    assert spectra.said("NOTE") == [] and "attempt" in take.load(again)
    spectra.later(30, service=again)
    [note] = spectra.said("NOTE")
    assert "SPEC-12 the take asked for at" in note and "was cut short" in note
    assert take.load(again) == {}


def test_a_hold_that_may_be_a_take_of_ours_is_not_called_somebody_elses(spectra):
    """Intent: the review of the deadline.  The take landed, its answer was
    lost and the record could not be read, so nothing was claimed."""
    def lost():
        spectra.our_take()
        spectra.system.answer("GET", spectra.base + "/ownership", 0, "ConnectionRefusedError")
        return 0, "TimeoutError"
    spectra.system.answer_with("POST", spectra.base + "/ownership/handover", lost)
    with pytest.raises(Failed, match="nothing here releases it"):
        spectra.take(minutes=5)
    spectra.later(10)
    spectra.system.answer_with("GET", spectra.base + "/ownership", spectra.record)
    spectra.runs("/engine/status", {"night_run": {"active": True}})
    spectra.later(1)                # nothing is reported during a run
    assert spectra.said("NOTE") == []
    spectra.runs("/engine/status", {"night_run": {"active": False}})
    spectra.later(30)
    assert spectra.owner == "spectra" and spectra.releases == []
    [note] = spectra.said("NOTE")
    assert "may be the take SPEC-12 asked for" in note and "`room release`" in note
    assert "did not make" not in note


@pytest.mark.parametrize("seconds", [1, 29, 40])
@pytest.mark.parametrize("answer", [(0, "TimeoutError"), (500, {"detail": "Internal Server Error"})])
def test_a_take_that_got_no_answer_never_claims_one_that_began_meanwhile(spectra, answer, seconds):
    """Intent: the reviews of the deadline.  The request leaves no trace, and
    somebody else takes the room while the service still waits for its answer:
    however soon that is, their hold does not carry the request's id."""
    def lost():
        spectra.system.clock += seconds
        spectra.somebody_takes()
        return answer
    spectra.system.answer_with("POST", spectra.base + "/ownership/handover", lost)
    with pytest.raises(Failed, match="nothing here releases it"):
        spectra.take(minutes=30)
    spectra.later(40)
    assert spectra.owner == "spectra" and spectra.releases == []


def test_a_take_that_was_slow_to_begin_and_answered_yes_is_released(spectra):
    """The wait before a take can be set as high as 30 seconds on top of Home
    Assistant's answer (`SPECTRA_PRETAKE_SETTLE_MS`)."""
    def slow():
        spectra.system.clock += 45
        return spectra.handover()
    spectra.system.answer_with("POST", spectra.base + "/ownership/handover", slow)
    spectra.take(minutes=5)
    spectra.later(6)
    assert spectra.owner == "released" and len(spectra.said("RELEASE")) == 1


def test_a_yes_never_claims_a_hold_that_began_right_after_it(spectra):
    """Intent: the review of the deadline.  Between Spectra's yes and the
    service's next look at the record, the room can change hands."""
    def answered():
        yes = spectra.handover()
        light_ownership.release("given back at once, from Spectra's own page")
        spectra.somebody_takes()
        return yes
    spectra.system.answer_with("POST", spectra.base + "/ownership/handover", answered)
    spectra.take(minutes=5)
    spectra.later(30)
    assert spectra.owner == "spectra" and spectra.releases == []


def test_a_yes_from_a_spectra_that_keeps_no_ids_is_released_at_its_deadline(spectra):
    """Intent, from the ask: a room take is released at its deadline.  Spectra
    is deployed apart from this service and can be rolled back to a version
    from before the ids."""
    def older():
        spectra.somebody_takes()
        return 200, {"result": "committed", "to": "spectra", "record": spectra.record()[1]}
    spectra.system.answer_with("POST", spectra.base + "/ownership/handover", older)
    spectra.take(minutes=5)
    spectra.later(6)
    assert spectra.owner == "released" and len(spectra.said("RELEASE")) == 1


def test_the_deadline_waits_for_another_run_to_finish(spectra):
    """The review: it must not fall in the middle of a deploy that restarts Spectra."""
    spectra.take(minutes=5)
    with spectra.service.only_one():
        spectra.later(6)
        assert spectra.owner == "spectra" and spectra.releases == []
    spectra.later(0.25)
    assert spectra.owner == "released" and len(spectra.said("RELEASE")) == 1


def test_a_refused_take_never_claims_the_take_that_was_in_its_way(spectra):
    def refused():
        spectra.somebody_takes()
        take.check(spectra.service)                # the thread, while the answer is still out
        return 409, {"detail": "a handover is already in flight"}
    spectra.system.answer_with("POST", spectra.base + "/ownership/handover", refused)
    with pytest.raises(Failed, match="already in flight"):
        spectra.take(minutes=5)
    spectra.later(30)
    assert spectra.owner == "spectra" and spectra.releases == []
    assert len(spectra.said("NOTE")) == 1


def test_a_refused_take_leaves_the_deadline_of_the_one_before_it(spectra):
    spectra.take(minutes=5)
    spectra.system.answer("POST", spectra.base + "/ownership/handover", 409,
                          {"detail": "spectra already owns the lights"})
    with pytest.raises(Failed):
        spectra.take(minutes=60)
    spectra.later(6)
    assert spectra.owner == "released"


@pytest.mark.parametrize("written,said", [(0, []), (1, ["BEFORE", "START", "END"])])
def test_no_deadline_on_file_means_no_take(spectra, monkeypatch, written, said):
    """The disk fills up before the first write, or before the one that says
    the request goes out."""
    write, room = take.write_json_whole, [None] * written

    def filling(*args):
        if not room:
            raise OSError("No space left on device")
        room.pop()
        write(*args)
    monkeypatch.setattr(take, "write_json_whole", filling)
    with pytest.raises(Failed, match="so the room was not taken"):
        spectra.take()
    assert spectra.owner == "released"
    assert [event for event in ("BEFORE", "START", "END") if spectra.said(event)] == said


def test_a_release_spectra_could_not_confirm_is_a_release_and_says_which(spectra):
    """Spectra answers 207 when the room was given back and a device did not
    confirm it; the room is not held any more."""
    def unconfirmed():
        light_ownership.release("owner panic release (API)")
        return 207, {"result": "released-unverified", "problems": ["strip-1 is still lit"]}
    spectra.system.answer_with("POST", spectra.base + "/ownership/release", unconfirmed)
    spectra.take(minutes=5)
    spectra.later(6)
    assert len(spectra.said("RELEASE")) == 1 and "strip-1 is still lit" in spectra.said("RELEASE")[0]
    spectra.take(minutes=5)
    answer = verbs.room(spectra.service, Context("infinitary", "SPEC-12"), {"do": "release"})
    assert answer["released"] is True and answer["verified"] is False
    assert "strip-1 is still lit" in spectra.said("RELEASE")[1]


def test_a_room_that_will_not_be_released_is_said_every_hour_and_tried_again(spectra):
    spectra.take(minutes=5)
    spectra.release_answer = (0, "ConnectionRefusedError")
    spectra.later(67)
    assert len(spectra.said("NOTE")) == 1 and "not released yet" in spectra.said("NOTE")[0]
    steps = [json.loads(line) for line in open(spectra.tmp_path / "public" / "steps.log")]
    assert [step["result"] for step in steps if "deadline" in step["step"]] == ["failed: not released"]
    spectra.release_answer = None
    spectra.later(1)
    assert spectra.owner == "released" and len(spectra.said("RELEASE")) == 1


def test_the_switchs_own_come_back_is_no_strangers_take(spectra):
    light_ownership.yield_to_engine(7)
    handover = light_ownership.begin_handover("spectra", switch=7)
    light_ownership.mark_quiesced(handover.token)
    light_ownership.commit(handover.token)
    spectra.later(30)
    assert spectra.said("NOTE") == []


def test_a_service_in_dry_run_releases_and_reports_nothing(spectra):
    spectra.take(minutes=5)
    spectra.service.config["dry_run"] = True
    spectra.later(30)
    assert spectra.owner == "spectra" and spectra.releases == []
    assert spectra.said("NOTE") == []


@pytest.mark.parametrize("agent,words", [
    ("HomeAssistant/2026.12.1 aiohttp/3.13.2 Python/3.13", "asked for by Home Assistant"),
    ("Mozilla/5.0 (Linux; Android 16) AppleWebKit/537.36", "asked for from a browser"),
    ("Python-urllib/3.12", "asked for by a program"),
])
def test_the_report_says_who_asked(spectra, agent, words):
    """A take from Home Assistant or a browser is the owner's own, and whoever
    reads the note must not have to look that up."""
    line = Caller(peer="127.0.0.1:40110", server="127.0.0.1:8010", user_agent=agent,
                  forwarded_for=None, process=None, reason="not on this host", elapsed_ms=1.2).line()
    spectra.system.reply(["journalctl"], Result(0, f"handover: REQUESTED to=spectra by {line}\n"))
    spectra.somebody_takes()
    spectra.later(1)
    assert words in spectra.said("NOTE")[0]
