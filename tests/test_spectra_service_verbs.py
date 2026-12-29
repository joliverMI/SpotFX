"""The menu, against fakes.

Nothing here reaches systemd, Home Assistant, the live apps or the network:
`FakeSystem` is the only path to a command or an HTTP call, and a test that
asserts "nothing ran" is asserting on the list it recorded.
"""
import json
import os

import pytest

from fx import light_ownership
from ops.spectra_service import config as conf
from ops.spectra_service import verbs
from ops.spectra_service.errors import Context, Failed, Off, Refused, Waiting
from ops.spectra_service.system import Result
from tests.spectra_service_fakes import (CheckoutSystem, FakeHA, FakeSystem, FakeTap, SpeakerSystem, build_service,
                                         write_testing)


def ctx(task="SPEC-12", user="infinitary", dry=False):
    return Context(user, task, dry=dry)


def room_is(system, service, owner="spectra", state="live"):
    system.answer("GET", service.config["spectra_url"] + "/api/ownership", 200, {"owner": owner})
    system.answer("GET", service.config["spectra_url"] + "/api/liveness", 200,
                  {"state": state, "healthy": True, "virtuals": {}, "devices": {}})
    system.answer("GET", service.config["spectra_url"] + "/api/rooms/capture-queue", 200,
                  {"running": False})
    system.answer("GET", service.config["spectra_url"] + "/api/devices", 200, {"devices": []})


# The menu itself.

def test_the_menu_has_no_restart_ledfx(tmp_path):
    """Report 7.2: the separate LedFX program is stopped and retired, so the
    service has no verb that could start it."""
    assert "ledfx" not in conf.RESTARTABLE
    assert "ledfx" not in conf.READ_UNITS
    service = build_service(tmp_path)
    with pytest.raises(Refused, match="retired"):
        verbs.restart(service, ctx(), {"target": "ledfx"})
    assert service.system.commands == []


def test_an_unknown_verb_is_refused_by_name(tmp_path):
    service = build_service(tmp_path)
    with pytest.raises(Refused, match="there is no fly verb"):
        verbs.handle(service, ctx(), "fly", {})


# status.

def test_status_answers_while_crew_access_is_off(tmp_path):
    """Phase 1's exit criterion: the read verbs answer to the infinitary
    account with the master switch OFF."""
    system = FakeSystem()
    service = build_service(tmp_path, system=system,
                            ha=FakeHA({conf.CREW_ACCESS: "off", conf.SLEEPING: "off"}))
    room_is(system, service)
    answer = verbs.handle(service, ctx(), "status", {})
    assert answer["crew_access"] == "off"
    assert "status" in answer["crew_access_off_because"]


@pytest.mark.parametrize("verb,request_", [
    ("logs", {"unit": "spectra"}), ("health", {}), ("files", {"do": "list"})])
def test_logs_health_and_files_answer_with_the_switch_off(tmp_path, verb, request_):
    system = FakeSystem()
    service = build_service(tmp_path, system=system,
                            ha=FakeHA({conf.CREW_ACCESS: "off", conf.SLEEPING: "off"}))
    room_is(system, service)
    assert verbs.handle(service, ctx(), verb, request_) is not None


def test_health_reaches_spectra_under_its_mount_prefix(tmp_path):
    """SPECTRA's standalone process mounts its whole app under `/spectra`
    (spectra/app.py's `_standalone`), so `health` and `status` must call
    `/spectra/api/...`, never bare `/api/...` — the real path 404s there and
    every field comes back null.  Faking only the real, prefixed path (not
    going through `room_is`'s convenience helper) is what would have caught
    the installed service's 8742 health check coming back all-null."""
    system = FakeSystem()
    service = build_service(tmp_path, system=system, ha=FakeHA({}))
    assert service.config["spectra_url"].endswith("/spectra")
    real = service.config["spectra_url"]
    system.answer("GET", real + "/api/liveness", 200,
                  {"state": "live", "healthy": True, "virtuals": {}, "devices": {}})
    system.answer("GET", real + "/api/devices", 200, {"devices": []})
    answer = verbs.health(service, ctx(), {})
    assert answer["healthy"] is True
    assert answer["first"] is not None
    assert answer["second"] is not None
    assert answer["devices"] is not None


def test_status_reports_an_unreadable_switch_as_unreadable_not_as_off(tmp_path):
    system = FakeSystem()
    service = build_service(tmp_path, system=system, ha=FakeHA({}))
    room_is(system, service)
    answer = verbs.handle(service, ctx(), "status", {})
    assert answer["crew_access"] == "unreadable"
    assert answer["sleeping"] == "unreadable"


# logs.

def test_logs_reads_only_the_units_on_the_list(tmp_path):
    service = build_service(tmp_path)
    with pytest.raises(Refused, match="logs reads"):
        verbs.logs(service, ctx(), {"unit": "ssh"})
    assert service.system.commands == []


def test_logs_redacts_a_key_shaped_value(tmp_path):
    system = FakeSystem()
    system.reply(["journalctl", "--user"], Result(
        0, "Dec 24 posting with token=eyJhbGciOiJIUzI1NiJ9.aaaaaaaaaaaa.bbbbbbbbbbbb\n"))
    service = build_service(tmp_path, system=system)
    answer = verbs.logs(service, ctx(), {"unit": "spectra", "lines": 10})
    assert "eyJhbGciOiJIUzI1NiJ9" not in answer["text"]
    assert "[hidden]" in answer["text"]


# restart.

def test_restart_spotfx_is_refused_while_spectra_owns_the_room(tmp_path):
    """The proxy and the bridge both live in spot-effects, so this restart
    takes every port-8000 address away while SPECTRA holds the lights."""
    system = FakeSystem()
    service = build_service(tmp_path, system=system)
    room_is(system, service, owner="spectra")
    write_testing(service)
    with pytest.raises(Refused, match="reverse proxy"):
        verbs.restart(service, ctx(), {"target": "spotfx"})
    assert not system.ran("restart", "spotfx")


def test_restart_spotfx_is_refused_while_the_new_engine_holds_the_room(tmp_path):
    """The ask: the restart-safety check also covers `owner: engine`."""
    system = FakeSystem()
    service = build_service(tmp_path, system=system)
    room_is(system, service, owner="engine", state="dark")
    write_testing(service)
    with pytest.raises(Refused, match="reverse proxy"):
        verbs.restart(service, ctx(), {"target": "spotfx"})
    assert not system.ran("restart", "spotfx")


@pytest.mark.parametrize("request_", [
    {"do": "release"}, {"do": "take", "reason": "a check", "minutes": 5}])
def test_the_room_verb_announces_nothing_while_the_new_engine_holds(tmp_path, request_):
    """The ask: under `owner: engine` nobody is told of a take or a release."""
    system, tap = FakeSystem(), FakeTap()
    service = build_service(tmp_path, system=system, tap=tap)
    room_is(system, service, owner="engine", state="dark")
    write_testing(service)
    with pytest.raises(Refused, match="new engine"):
        verbs.room(service, ctx(), request_)
    assert not [r for r in system.requests if r[0] == "POST"]
    assert tap.asked == []
    assert not os.path.exists(service.config["channel_status"])


def test_a_take_is_refused_while_a_handover_is_in_flight(tmp_path):
    """With the record naming a handover in flight and liveness answering
    `released`, a take is refused before any announcement, phone ask or
    POST."""
    system, tap = FakeSystem(now=_at(14, 0)), FakeTap()
    service = build_service(tmp_path, system=system, tap=tap)
    room_is(system, service, owner=light_ownership.HANDING_OVER, state="released")
    write_testing(service)
    with pytest.raises(Refused, match="handover is part way through"):
        verbs.room(service, ctx(), {"do": "take", "reason": "a check", "minutes": 5})
    assert not [r for r in system.requests if r[0] == "POST"]
    assert tap.asked == []
    assert not os.path.exists(service.config["channel_status"])


def test_restart_spectra_stays_open_while_a_handover_is_in_flight(tmp_path):
    """A follow-up to the review of #637: a crash can leave the record at
    `handing-over`, which refuses every room verb and both switch calls.
    Restarting spectra is the way out (Disco Lights lands a stale handover
    back at its from-owner when it starts, which
    tests/test_spectra_start_lands_an_orphaned_handover.py holds), so the
    handover check must not reach it.  The block is the one a come-back
    that crashed leaves, as `GET /api/ownership` answers it."""
    system = FakeSystem(now=_at(14, 0))
    service = build_service(tmp_path, system=system)
    room_is(system, service, owner=light_ownership.HANDING_OVER, state="dark")
    system.answer("GET", service.config["spectra_url"] + "/api/ownership", 200,
                  {"owner": light_ownership.HANDING_OVER, "switch": 4,
                   "handover": {"from": light_ownership.ENGINE,
                                "to": light_ownership.SPECTRA,
                                "step": light_ownership.STEP_QUIESCING,
                                "started_at": 1_799_990_000.0,
                                "token": "0f3a9c27b1d84e65"}})
    write_testing(service)
    with pytest.raises(Refused, match="handover is part way through"):
        verbs.room(service, ctx(), {"do": "take", "reason": "a check", "minutes": 5})
    answer = verbs.restart(service, ctx(), {"target": "spectra"})
    assert answer["restarted"] == ["spectra"]
    assert system.ran("restart", "spectra")


def test_restart_is_refused_while_a_night_run_is_going(tmp_path):
    system = FakeSystem()
    service = build_service(tmp_path, system=system)
    room_is(system, service)
    write_testing(service)
    path = os.path.join(service.config["repo"], "storage/spectra/night_runs.json")
    with open(path, "w") as file:
        json.dump({"nights": [{"run_id": "a", "state": "running"}]}, file)
    with pytest.raises(Refused, match="night run"):
        verbs.restart(service, ctx(), {"target": "spectra"})
    assert not system.ran("restart", "spectra")


def test_restart_is_refused_while_a_capture_is_running(tmp_path):
    system = FakeSystem()
    service = build_service(tmp_path, system=system)
    room_is(system, service)
    system.answer("GET", service.config["spectra_url"] + "/api/rooms/capture-queue", 200,
                  {"running": True})
    write_testing(service)
    with pytest.raises(Refused, match="capture"):
        verbs.restart(service, ctx(), {"target": "spectra"})


def test_restart_needs_the_master_switch(tmp_path):
    system = FakeSystem()
    service = build_service(tmp_path, system=system,
                            ha=FakeHA({conf.CREW_ACCESS: "off", conf.SLEEPING: "off"}))
    room_is(system, service)
    with pytest.raises(Off):
        verbs.restart(service, ctx(), {"target": "spectra"})
    assert system.commands == []


def test_restart_with_the_testing_switch_open_announces_all_three_events(tmp_path):
    system = FakeSystem()
    service = build_service(tmp_path, system=system)
    room_is(system, service)
    write_testing(service)
    answer = verbs.restart(service, ctx(), {"target": "spectra"})
    assert answer["restarted"] == ["spectra"]
    assert system.ran("restart", "spectra")
    said = open(service.config["channel_status"]).read()
    for event in ("BEFORE:", "START:", "END:"):
        assert event in said
    steps = open(os.path.join(service.config["public_dir"], "steps.log")).read()
    assert "restart spectra" in steps


def test_restart_asks_his_phone_when_the_testing_switch_is_closed(tmp_path):
    system, tap = FakeSystem(), FakeTap(allow=True)
    service = build_service(tmp_path, system=system, tap=tap)
    room_is(system, service)
    verbs.restart(service, ctx(), {"target": "spectra"})
    assert tap.asked and "restart the spectra service" in tap.asked[0][1]


def test_a_refused_tap_restarts_nothing(tmp_path):
    system, tap = FakeSystem(), FakeTap(allow="refuse")
    service = build_service(tmp_path, system=system, tap=tap)
    room_is(system, service)
    with pytest.raises(Refused):
        verbs.restart(service, ctx(), {"target": "spectra"})
    assert not system.ran("restart", "spectra")


def test_the_phone_is_not_asked_while_the_house_sleeps(tmp_path):
    system, tap = FakeSystem(), FakeTap()
    service = build_service(tmp_path, system=system, tap=tap,
                            ha=FakeHA({conf.CREW_ACCESS: "on", conf.SLEEPING: "on"}))
    room_is(system, service)
    with pytest.raises(Waiting, match="sleeping"):
        verbs.restart(service, ctx(), {"target": "spectra"})
    assert tap.asked == []


def test_a_failed_restart_is_a_failure_and_an_END_announcement(tmp_path):
    system = FakeSystem()
    system.reply(["systemctl", "--user", "restart"], Result(1, "", "Job failed"))
    service = build_service(tmp_path, system=system)
    room_is(system, service)
    write_testing(service)
    with pytest.raises(Exception, match="restart failed"):
        verbs.restart(service, ctx(), {"target": "spectra"})
    assert "END:" in open(service.config["channel_status"]).read()


# dry run.

@pytest.mark.parametrize("verb,request_", [
    ("restart", {"target": "spectra"}),
    ("room", {"do": "take", "reason": "a check", "minutes": 5}),
    ("music", {"do": "snapserver-restart"}),
    ("music", {"do": "spotify-recreate"}),
    ("hold", {"do": "deploy", "pr": "#583", "reason": "his call"}),
])
def test_every_live_verb_has_a_dry_run_that_runs_nothing(tmp_path, verb, request_):
    system, tap = FakeSystem(), FakeTap()
    service = build_service(tmp_path, system=system, tap=tap, dry_run=True)
    room_is(system, service)
    answer = verbs.handle(service, ctx(dry=True), verb, request_)
    assert answer["dry_run"] is True
    assert system.commands == []
    assert tap.asked == []


def test_global_dry_run_mode_covers_a_request_that_did_not_ask_for_it(tmp_path):
    system, tap = FakeSystem(), FakeTap()
    service = build_service(tmp_path, system=system, tap=tap, dry_run=True)
    room_is(system, service)
    answer = verbs.restart(service, ctx(dry=False), {"target": "spectra"})
    assert answer["dry_run"] is True
    assert system.commands == []


# deploy and rollback.

def _deploy_ready(system, service, commit="abc1234", head="0001111"):
    system.reply(["git", "rev-parse", "HEAD"], Result(0, head + "\n"))
    system.reply(["git", "rev-parse", service.config["branch"]], Result(0, commit + "\n"))
    system.reply(["git", "merge-base"], Result(0, ""))
    system.reply(["git", "diff", "--name-only"], Result(0, "spectra/services/house.py\n"))
    system.reply(["git", "merge", "--ff-only"], Result(0, ""))


def test_a_deploy_of_a_commit_not_on_master_is_refused(tmp_path):
    system = FakeSystem()
    service = build_service(tmp_path, system=system)
    room_is(system, service)
    _deploy_ready(system, service)
    system.reply(["git", "merge-base"], Result(1, "", "not an ancestor"))
    with pytest.raises(Refused, match="not on origin/master"):
        verbs.deploy(service, ctx(), {"commit": "abc1234"})
    assert not system.ran("merge", "--ff-only")


def test_a_held_commit_is_not_deployed(tmp_path):
    system = FakeSystem()
    service = build_service(tmp_path, system=system)
    room_is(system, service)
    _deploy_ready(system, service)
    with open(os.path.join(service.config["repo"], "storage/spectra/held_deploys.json"), "w") as file:
        json.dump({"abc1234": "waiting on his room check"}, file)
    with pytest.raises(Refused, match="held-deploy list"):
        verbs.deploy(service, ctx(), {"commit": "abc1234"})
    assert not system.ran("merge", "--ff-only")


def test_a_deploy_restarts_only_the_unit_whose_code_moved(tmp_path):
    system = FakeSystem()
    service = build_service(tmp_path, system=system)
    room_is(system, service)
    _deploy_ready(system, service)
    write_testing(service)
    answer = verbs.deploy(service, ctx(), {"commit": "abc1234"})
    assert answer["units"] == ["spectra"]
    assert not system.ran("restart", "spotfx")


def test_a_frontend_only_deploy_restarts_nothing(tmp_path):
    system = CheckoutSystem(tmp_path / "repo")
    service = build_service(tmp_path, system=system)
    room_is(system, service)
    write_testing(service)
    answer = verbs.deploy(service, ctx(), {"commit": system.commit({"spectra/web/src/page.txt": "two"})})
    assert answer["units"] == []
    assert not system.ran("restart")


@pytest.mark.parametrize("changed,unit", [
    ("capture_lane/lane.py", "spotfx-capture-lane"),
    ("jukebox_guest/app.py", "spotfx-jukebox-guest"),
])
def test_the_capture_lane_and_the_guest_page_restart_their_own_unit(tmp_path, changed, unit):
    """The ask: a capture lane or guest page change restarts its own unit.
    Neither drops the proxy or drives a light, so it goes ahead while
    Spectra owns the room, where a spotfx restart is refused."""
    system = FakeSystem()
    service = build_service(tmp_path, system=system)
    room_is(system, service, owner="spectra")
    _deploy_ready(system, service)
    system.reply(["git", "diff", "--name-only"], Result(0, changed + "\n"))
    write_testing(service)
    assert verbs.deploy(service, ctx(), {"commit": "abc1234"})["units"] == [unit]
    assert ["systemctl", "--user", "restart", unit] in system.commands
    said = open(service.config["channel_status"]).read()
    assert "the lights are not touched" in said and "go dark" not in said


def test_a_change_to_the_shared_key_code_restarts_everything_that_reads_it(tmp_path):
    """`routers/jukebox_guest_router.py` and `services/jukebox/lane_client.py`
    import the two key files into spotfx, and `capture_lane/key.py` is built
    on the guest page's."""
    system = FakeSystem()
    service = build_service(tmp_path, system=system)
    room_is(system, service, owner="released")
    _deploy_ready(system, service)
    system.reply(["git", "diff", "--name-only"], Result(0, "jukebox_guest/key.py\n"))
    write_testing(service)
    assert set(verbs.deploy(service, ctx(), {"commit": "abc1234"})["units"]) == {
        "spotfx", "spotfx-capture-lane", "spotfx-jukebox-guest"}


BOTH = {"spotfx", "spotfx-capture-lane"}


@pytest.mark.parametrize("changed,units", [
    # `main.py`, `spectra/app.py` and `capture_lane/lane.py` each import it.
    ("fx/light_ownership.py", {"spectra", *BOTH}),
    # `capture_lane/lane.py` imports these beside SpotFX.
    ("services/audio_analyzer.py", BOTH),
    ("api/spotify_capture.py", BOTH),
    ("config.py", BOTH),
    # `services/librosa_service.py` and `services/tune_scheduler.py` import these.
    ("bench/simulate.py", BOTH),
    ("scripts/tune_triggers.py", BOTH),
    ("scripts/seed_seasons.py", set()),
    # `services/jukebox/lane_client.py` reads the lane's key with it.
    ("capture_lane/key.py", BOTH),
    # All four run from the one environment a deploy installs this file into.
    ("requirements.txt", {"spectra", "spotfx-jukebox-guest", *BOTH}),
    ("requirements-dev.txt", set()),
])
def test_a_deploy_restarts_every_unit_that_runs_the_changed_code(tmp_path, changed, units):
    """The review of the unit choice: shared code restarts every unit that
    imports it, or two programs disagree, such as about who owns the lights."""
    system = FakeSystem()
    service = build_service(tmp_path, system=system)
    room_is(system, service, owner="released")
    _deploy_ready(system, service)
    system.reply(["git", "diff", "--name-only"], Result(0, changed + "\n"))
    write_testing(service)
    assert set(verbs.deploy(service, ctx(), {"commit": "abc1234"})["units"]) == units


def test_the_capture_lane_can_be_restarted_by_itself_while_spectra_owns_the_room(tmp_path):
    system = FakeSystem()
    service = build_service(tmp_path, system=system)
    room_is(system, service, owner="spectra")
    write_testing(service)
    verbs.restart(service, ctx(), {"target": "spotfx-capture-lane"})
    assert ["systemctl", "--user", "restart", "spotfx-capture-lane"] in system.commands
    assert "go dark" not in open(service.config["channel_status"]).read()


def test_a_deploy_that_cannot_read_what_changed_goes_no_further(tmp_path):
    """No answer from git used to read as "nothing changed": a deploy that
    restarted nothing and said it was done."""
    system = FakeSystem()
    service = build_service(tmp_path, system=system)
    room_is(system, service)
    _deploy_ready(system, service)
    system.reply(["git", "diff", "--name-only"], Result(128, "", "bad object"))
    write_testing(service)
    with pytest.raises(Failed, match="did not say what changed"):
        verbs.deploy(service, ctx(), {"commit": "abc1234"})
    assert not system.ran("merge", "--ff-only")


def test_a_failed_web_build_stops_the_deploy_before_any_restart(tmp_path):
    system = FakeSystem()
    service = build_service(tmp_path, system=system)
    room_is(system, service)
    _deploy_ready(system, service)
    system.reply(["git", "diff", "--name-only"], Result(0, "spectra/web/src/app.tsx\nspectra/x.py\n"))
    system.reply(["npm", "run", "build"], Result(1, "", "build error"))
    write_testing(service)
    with pytest.raises(Exception, match="nothing was restarted: the spectra page: build error"):
        verbs.deploy(service, ctx(), {"commit": "abc1234"})
    assert not system.ran("restart", "spectra")
    assert system.ran("reset", "--hard", "0001111")


def test_a_deploy_leaves_a_run_record_a_rollback_can_use(tmp_path):
    system = FakeSystem()
    service = build_service(tmp_path, system=system)
    room_is(system, service)
    _deploy_ready(system, service)
    write_testing(service)
    done = verbs.deploy(service, ctx(), {"commit": "abc1234"})
    record = service.records.load_run(done["run"])
    assert record["previous_head"] == "0001111"
    verbs.rollback(service, ctx(), {"run": done["run"]})
    assert system.ran("reset", "--hard", "0001111")


def test_a_rollback_starts_no_unit_this_service_may_not_restart(tmp_path):
    """Intent: the review of the unit choice.  A run record is a file, and a
    unit named in it can be retired by now or written in by hand."""
    system = FakeSystem()
    service = build_service(tmp_path, system=system)
    room_is(system, service)
    _deploy_ready(system, service)
    write_testing(service)
    done = verbs.deploy(service, ctx(), {"commit": "abc1234"})
    record = service.records.load_run(done["run"])
    service.records.save_run({**record, "units": ["ledfx", "spectra", "sshd"]})
    system.commands.clear()
    assert verbs.rollback(service, ctx(), {"run": done["run"]})["units"] == ["spectra"]
    assert [argv for argv in system.commands if "restart" in argv] == [
        ["systemctl", "--user", "restart", "spectra"]]


@pytest.mark.parametrize("changed,installs", [("requirements.txt", True), ("requirements-dev.txt", False)])
def test_a_deploy_installs_the_list_the_units_run_from_and_no_other(tmp_path, changed, installs):
    """Intent: the review of the unit choice: what is installed and what is
    restarted for it go by the same file."""
    system = FakeSystem()
    service = build_service(tmp_path, system=system)
    room_is(system, service, owner="released")
    _deploy_ready(system, service)
    system.reply(["git", "diff", "--name-only"], Result(0, changed + "\n"))
    write_testing(service)
    done = verbs.deploy(service, ctx(), {"commit": "abc1234"})
    assert any("requirements.txt" in argv for argv in system.commands) is installs
    assert bool(done["units"]) is installs


def test_a_rollback_also_restarts_what_a_later_deploy_moved(tmp_path):
    """The checkout goes back past both deploys, so the capture lane would
    otherwise go on running code that is no longer there."""
    system = FakeSystem()
    service = build_service(tmp_path, system=system)
    room_is(system, service)
    _deploy_ready(system, service)
    write_testing(service)
    done = verbs.deploy(service, ctx(), {"commit": "abc1234"})
    assert done["units"] == ["spectra"]
    system.reply(["git", "diff", "--name-only"], Result(0, "spectra/services/house.py\ncapture_lane/pcm.py\n"))
    answer = verbs.rollback(service, ctx(), {"run": done["run"]})
    assert answer["units"] == ["spectra", "spotfx-capture-lane"]
    assert ["systemctl", "--user", "restart", "spectra", "spotfx-capture-lane"] in system.commands


# deploy and rollback share restart's gates (report 3.2: "as restart").

def test_a_deploy_touching_spotfx_is_refused_while_spectra_owns_the_room(tmp_path):
    system = FakeSystem()
    service = build_service(tmp_path, system=system)
    room_is(system, service, owner="spectra")
    _deploy_ready(system, service)
    system.reply(["git", "diff", "--name-only"], Result(0, "services/settings_agent.py\n"))
    write_testing(service)
    with pytest.raises(Refused, match="reverse proxy"):
        verbs.deploy(service, ctx(), {"commit": "abc1234"})
    assert not system.ran("merge", "--ff-only")
    assert not system.ran("restart")


def test_a_deploy_is_refused_while_a_night_run_is_going(tmp_path):
    system = FakeSystem()
    service = build_service(tmp_path, system=system)
    room_is(system, service)
    _deploy_ready(system, service)
    path = os.path.join(service.config["repo"], "storage/spectra/night_runs.json")
    with open(path, "w") as file:
        json.dump({"nights": [{"run_id": "a", "state": "running"}]}, file)
    write_testing(service)
    with pytest.raises(Refused, match="night run"):
        verbs.deploy(service, ctx(), {"commit": "abc1234"})
    assert not system.ran("merge", "--ff-only")
    assert not system.ran("restart")


def test_a_rollback_touching_spotfx_is_refused_while_spectra_owns_the_room(tmp_path):
    system = FakeSystem()
    service = build_service(tmp_path, system=system)
    room_is(system, service, owner="released")   # so the deploy itself goes through
    _deploy_ready(system, service)
    system.reply(["git", "diff", "--name-only"], Result(0, "services/settings_agent.py\n"))
    write_testing(service)
    done = verbs.deploy(service, ctx(), {"commit": "abc1234"})
    assert "spotfx" in done["units"]
    room_is(system, service, owner="spectra")     # now she holds it, for the rollback
    with pytest.raises(Refused, match="reverse proxy"):
        verbs.rollback(service, ctx(), {"run": done["run"]})
    assert not system.ran("reset", "--hard", "0001111")


def test_a_rollback_is_refused_while_a_night_run_is_going(tmp_path):
    system = FakeSystem()
    service = build_service(tmp_path, system=system)
    room_is(system, service)
    _deploy_ready(system, service)
    write_testing(service)
    done = verbs.deploy(service, ctx(), {"commit": "abc1234"})
    path = os.path.join(service.config["repo"], "storage/spectra/night_runs.json")
    with open(path, "w") as file:
        json.dump({"nights": [{"run_id": "a", "state": "running"}]}, file)
    with pytest.raises(Refused, match="night run"):
        verbs.rollback(service, ctx(), {"run": done["run"]})
    assert not system.ran("reset", "--hard")


def test_a_rollback_of_a_frontend_only_deploy_restarts_nothing(tmp_path):
    """A deploy that restarted nothing records `"units": []`, not a missing
    key — rolling it back must restart nothing either, not fall through to
    "restart everything"."""
    system = CheckoutSystem(tmp_path / "repo")
    service = build_service(tmp_path, system=system)
    room_is(system, service)
    write_testing(service)
    done = verbs.deploy(service, ctx(), {"commit": system.commit({"spectra/web/src/page.txt": "two"})})
    assert done["units"] == []
    answer = verbs.rollback(service, ctx(), {"run": done["run"]})
    assert answer["units"] == []
    assert not system.ran("restart")
    assert system.ran("reset", "--hard", system.first)


# the room.

def test_a_take_names_its_own_deadline(tmp_path):
    system = FakeSystem()
    service = build_service(tmp_path, system=system)
    room_is(system, service)
    write_testing(service)
    for minutes in (0, 121):
        with pytest.raises(Refused, match="deadline"):
            verbs.room(service, ctx(), {"do": "take", "reason": "a check", "minutes": minutes})


def test_a_take_says_why(tmp_path):
    service = build_service(tmp_path)
    room_is(service.system, service)
    with pytest.raises(Refused, match="say why"):
        verbs.room(service, ctx(), {"do": "take", "minutes": 5})


def test_a_take_of_a_room_spectra_does_not_hold_is_refused_at_night(tmp_path):
    system = FakeSystem(now=_at(23, 15))
    service = build_service(tmp_path, system=system)
    room_is(system, service, owner="released", state="dark")
    write_testing(service)
    with pytest.raises(Refused, match="22:30"):
        verbs.room(service, ctx(), {"do": "take", "reason": "a check", "minutes": 5})
    assert system.requests and all("handover" not in url for _, url, _ in system.requests)


def test_a_take_writes_all_four_announcements_with_its_release(tmp_path):
    system = FakeSystem(now=_at(14, 0))
    service = build_service(tmp_path, system=system)
    room_is(system, service)
    system.answer("POST", service.config["spectra_url"] + "/api/ownership/handover", 200, {"owner": "spectra"})
    system.answer("POST", service.config["spectra_url"] + "/api/ownership/release", 200, {"owner": "released"})
    write_testing(service)
    verbs.room(service, ctx(), {"do": "take", "reason": "a check", "minutes": 5})
    verbs.room(service, ctx(), {"do": "release", "reason": "done"})
    said = open(service.config["channel_status"]).read()
    for event in ("BEFORE:", "START:", "END:", "RELEASE:"):
        assert event in said


def _at(hour, minute):
    """A timestamp at this local hour, so the night rule can be exercised."""
    import time
    today = time.localtime(1_800_000_000)
    return time.mktime((today.tm_year, today.tm_mon, today.tm_mday, hour, minute, 0, 0, 0, -1))


# the api passthrough.

def test_every_get_passes_and_a_write_needs_the_allow_list(tmp_path):
    system = FakeSystem()
    service = build_service(tmp_path, system=system)
    room_is(system, service)
    system.answer("GET", service.config["spectra_url"] + "/api/energy", 200, {"energy": 1})
    assert verbs.api(service, ctx(), {"path": "/api/energy"})["status"] == 200
    with pytest.raises(Refused, match="allow-list"):
        verbs.api(service, ctx(), {"method": "POST", "path": "/api/energy", "body": {}})


def test_anything_that_drives_light_is_refused_by_the_api_verb(tmp_path):
    service = build_service(tmp_path)
    for path in ("/api/ownership/handover", "/api/engine/event", "/api/fire"):
        with pytest.raises(Refused, match="room take|refused here"):
            verbs.api(service, ctx(), {"method": "POST", "path": path, "body": {}})
        with pytest.raises(Refused):
            verbs.api(service, ctx(), {"method": "GET", "path": path})


def test_an_allowed_write_snapshots_first_and_leaves_an_undo(tmp_path):
    system = FakeSystem()
    service = build_service(tmp_path, system=system)
    room_is(system, service)
    write_testing(service)
    with open(os.path.join(service.config["repo"], "storage/spectra/scenes.json"), "w") as file:
        json.dump({"scenes": []}, file)
    system.answer("PUT", service.config["spectra_url"] + "/api/scenes/1", 200, {"ok": True})
    answer = verbs.api(service, ctx(), {"method": "PUT", "path": "/api/scenes/1", "body": {"name": "x"}})
    record = service.records.load_run(answer["run"])
    assert record["undo"]["snapshot"] == answer["snapshot"]


# script, music, kiosk, hold: the tap-only half.

def test_script_runs_only_an_allow_listed_script(tmp_path):
    service = build_service(tmp_path)
    with pytest.raises(Refused, match="script runs one of"):
        verbs.script(service, ctx(), {"name": "../../bin/sh"})
    assert service.system.commands == []


def test_script_apply_needs_his_tap_even_with_testing_open(tmp_path):
    system, tap = FakeSystem(), FakeTap()
    service = build_service(tmp_path, system=system, tap=tap)
    write_testing(service)
    verbs.script(service, ctx(), {"name": conf.SCRIPTS[0], "apply": True})
    assert tap.asked and "APPLY" in tap.asked[0][1]


def test_music_is_his_tap_every_time_and_never_while_he_sleeps(tmp_path):
    system, tap = FakeSystem(), FakeTap()
    service = build_service(tmp_path, system=system, tap=tap,
                            ha=FakeHA({conf.CREW_ACCESS: "on", conf.SLEEPING: "on"}))
    with pytest.raises(Refused, match="sleeping"):
        verbs.music(service, ctx(), {"do": "snapserver-restart"})
    assert tap.asked == [] and system.commands == []


def test_snapserver_restart_saves_and_puts_back_the_volumes(tmp_path):
    """The verb end to end; `test_spectra_service_speakers.py` has the rest."""
    system = SpeakerSystem([{"stream": "Spotify", "muted": False, "speakers": {
        "c1": {"name": "Shelf", "percent": 42, "muted": False}}}])
    service = build_service(tmp_path, system=system, tap=FakeTap())
    write_testing(service)
    answer = verbs.music(service, ctx(), {"do": "snapserver-restart"})
    assert answer["clients"] == answer["restored"] == 1
    assert system.ran("docker", "restart", "snapserver")
    assert system.speakers["c1"]["percent"] == 42


def test_the_held_deploy_list_is_his_tap_only(tmp_path):
    system, tap = FakeSystem(), FakeTap()
    service = build_service(tmp_path, system=system, tap=tap)
    write_testing(service)                     # open, and it still asks
    verbs.hold(service, ctx(), {"do": "deploy", "pr": "#583", "reason": "his call"})
    assert tap.asked
    held = json.load(open(os.path.join(service.config["repo"],
                                       service.config["held_deploys"])))
    assert held == {"#583": "his call"}


def test_a_dry_run_hold_does_not_contend_for_the_lock(tmp_path):
    """A dry-run preview changes nothing, so it must never be blocked by
    unrelated in-progress work holding the one-run-at-a-time lock."""
    system, tap = FakeSystem(), FakeTap()
    service = build_service(tmp_path, system=system, tap=tap)
    write_testing(service)
    with service.only_one():
        answer = verbs.hold(service, ctx(dry=True),
                            {"do": "deploy", "pr": "#583", "reason": "his call"})
    assert answer["dry_run"] is True
    assert answer["would"]["held_deploys"] == ["#583"]
    assert tap.asked == []
    assert not os.path.exists(os.path.join(service.config["repo"], service.config["held_deploys"]))


def test_releasing_a_hold_that_is_not_there_is_refused(tmp_path):
    service = build_service(tmp_path, tap=FakeTap())
    with pytest.raises(Refused, match="not on the held-deploy list"):
        verbs.hold(service, ctx(), {"do": "release", "pr": "#1"})


def test_the_kiosk_is_refused_when_the_service_does_not_know_one(tmp_path):
    service = build_service(tmp_path, tap=FakeTap())
    with pytest.raises(Refused, match="does not know the kiosk"):
        verbs.kiosk(service, ctx(), {"do": "update-client"})


# storage snapshots.

def test_a_snapshot_and_its_diff_name_files_and_never_carry_their_contents(tmp_path):
    service = build_service(tmp_path)
    path = os.path.join(service.config["repo"], "storage/spectra/scenes.json")
    with open(path, "w") as file:
        json.dump({"secret-looking": "value"}, file)
    first = service.snapshot(ctx(), "before")
    with open(path, "w") as file:
        json.dump({"secret-looking": "changed"}, file)
    diff = service.diff(first["snapshot"])
    assert diff["changed"] == ["storage/spectra/scenes.json"]
    assert "changed" not in json.dumps(diff["added"])
    assert "value" not in json.dumps(diff)
