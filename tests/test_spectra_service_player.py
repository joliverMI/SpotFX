"""`music spotify-recreate`, against a stand-in docker.

Intent, from the ask this call was fixed for: the call recreates the player's
container and answers `recreated` only when it did.  The runbook adds the
order: the player's state is saved before the container goes.  The review of
that fix adds two things: the answer says that the music will not resume by
itself, and the call holds off for 10 minutes after the watchdog recreated the
player.
"""
import json
import time
from datetime import datetime

import pytest

from ops.spectra_service import verbs
from ops.spectra_service.errors import Context, Failed, Refused
from ops.spectra_service.system import Result
from tests.spectra_service_fakes import FakeSystem, FakeTap, build_service

OLD = "3f1c9a7be2d04c5d8e6f7a8b9c0d1e2f3a4b5c6d7e8f9a0b1c2d3e4f5a6b7c8d"
NEW = "9d8c7b6a5f4e3d2c1b0a9f8e7d6c5b4a3f2e1d0c9b8a7f6e5d4c3b2a1f0e9d8c"


class Docker:
    """The one container named `spotify`, as `docker ps` prints it, and what
    `docker compose up` leaves behind."""

    def __init__(self, system, leaves=(NEW, "running"), code=0, err=""):
        self.now, self.leaves = (OLD, "running"), leaves
        self.code, self.err = code, err
        system.reply(["docker", "ps"], self.ps)
        system.reply(["docker", "compose"], self.compose)

    def ps(self, argv):
        if self.now is None:
            return Result(1, "", "Cannot connect to the Docker daemon")
        return Result(0, " ".join(self.now) + "\n" if self.now else "")

    def compose(self, argv):
        self.now = self.leaves
        return Result(self.code, "", self.err)


def log_line(system, ago, words, name="watchdog.log"):
    """One line of the watchdog's log, in the shape its logging format gives."""
    at = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(system.now() - ago))
    return name, f"{at},417 {words}\n"


def save(system, ago, reason):
    """The `meta.json` of one of the watchdog's dated saves."""
    at = system.now() - ago
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime(at))
    return f"diag/{stamp}/meta.json", json.dumps({
        "saved_at": stamp, "saved_at_epoch": at, "reason": reason, "note": None,
        "recoveries_last_hour": 1, "files": ["mpris.txt"], "skipped": []}, indent=1)


def write(tmp_path, record):
    name, text = record
    (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
    with open(tmp_path / name, "a") as file:
        file.write(text)


def recreate(tmp_path, system, tap=None):
    write(tmp_path, log_line(system, 86400, "INFO starting; poll=10s stuck=30s suspect=60s cooldown=600s max=3/h"))
    service = build_service(tmp_path, system=system, tap=tap or FakeTap())
    return service, lambda: verbs.music(service, Context("infinitary", "SPEC-12"),
                                        {"do": "spotify-recreate"})


def test_it_saves_the_state_then_recreates_that_one_container(tmp_path):
    system = FakeSystem()
    Docker(system)
    service, call = recreate(tmp_path, system)
    answer = call()
    changing = [argv for argv in system.commands if argv[:2] != ["docker", "ps"]]
    save, up = changing
    assert save[1:3] == ["/home/javi/spotify-stack/watchdog/watchdog.py", "--save-diag"]
    assert up == ["docker", "compose", "--project-directory", "/home/javi/spotify-stack",
                  "up", "-d", "--no-deps", "--no-build", "--force-recreate", "spotify"]
    assert answer["recreated"] == "spotify"
    assert (answer["replaced"], answer["container"]) == ("3f1c9a7be2d0", "9d8c7b6a5f4e")
    assert ("the music will not resume until someone selects the Serenity source and presses play"
            in answer["not_done"])


@pytest.mark.parametrize("leaves,code,err,says", [
    ((OLD, "running"), 0, "", "not recreated: it is the same container"),
    ((OLD, "running"), 1, "no configuration file provided", "no configuration file provided"),
    ((), 1, "driver failed", "there is no player container now"),
    ((NEW, "restarting"), 0, "", "it is restarting, not running"),
    (None, 0, "", "not known whether"),
])
def test_it_never_answers_recreated_for_a_player_that_was_not(tmp_path, leaves, code, err, says):
    system = FakeSystem()
    Docker(system, leaves, code, err)
    service, call = recreate(tmp_path, system)
    with pytest.raises(Failed, match=says):
        call()
    steps = open(tmp_path / "public" / "steps.log").read().splitlines()
    assert json.loads(steps[-1])["result"] == "failed: Failed"


def test_nothing_is_recreated_when_docker_does_not_answer(tmp_path):
    system = FakeSystem()
    Docker(system).now = None
    service, call = recreate(tmp_path, system)
    with pytest.raises(Failed, match="nothing was recreated"):
        call()
    assert [argv[:2] for argv in system.commands] == [["docker", "ps"]]


def test_a_save_that_fails_is_said_and_does_not_hold_up_the_repair(tmp_path):
    system = FakeSystem()
    Docker(system)
    system.reply(["/usr/bin/python3"], Result(1, "", "DIAG: cannot create the folder\n"))
    service, call = recreate(tmp_path, system)
    answer = call()
    assert answer["recreated"] == "spotify"
    assert answer["diagnostics"] == "not saved: DIAG: cannot create the folder"


def test_a_new_running_player_is_reported_with_what_compose_complained_of(tmp_path):
    system = FakeSystem()
    Docker(system, code=124, err="timed out after 180s")
    service, call = recreate(tmp_path, system)
    answer = call()
    assert answer["recreated"] == "spotify"
    assert "timed out after 180s" in answer["warning"]


MINUTE = 60
WATCHDOGS_OWN = [
    lambda system, ago: log_line(system, ago, "WARNING RECOVERY: recreating the spotify container only"),
    lambda system, ago: log_line(system, ago, "WARNING QUIET RESTART: playlist end (flag since 04:58:10, "
                                              "entry #4) at 2027-01-15T04:59:20+00:00"),
    lambda system, ago: log_line(system, ago, "WARNING RECOVERY: recreating the spotify container only",
                                 name="watchdog.log.1"),
    lambda system, ago: save(system, ago, "watchdog rebuild: stuck flag already set"),
    lambda system, ago: save(system, ago, "quiet restart: playlist end"),
]


@pytest.mark.parametrize("record", WATCHDOGS_OWN)
def test_it_holds_off_for_ten_minutes_after_the_watchdog_recreated_the_player(tmp_path, record):
    system, tap = FakeSystem(), FakeTap()
    Docker(system)
    service, call = recreate(tmp_path, system, tap)
    write(tmp_path, record(system, 9 * MINUTE))
    with pytest.raises(Refused, match="spotify-watchdog recreated the player at"):
        call()
    assert system.commands == [] and tap.asked == []
    system.clock += 2 * MINUTE
    assert call()["recreated"] == "spotify"


@pytest.mark.parametrize("record", [
    lambda system: save(system, MINUTE, "hand restart"),
    lambda system: log_line(system, MINUTE, "WARNING QUIET RESTART CHECK 5 min on: Home Assistant's Spotify "
                                            "source='Serenity' source_list=['Serenity'] - Serenity is there"),
])
def test_only_a_recreate_of_the_watchdogs_own_holds_it_off(tmp_path, record):
    system = FakeSystem()
    Docker(system)
    service, call = recreate(tmp_path, system)
    write(tmp_path, record(system))
    assert call()["recreated"] == "spotify"


def test_a_recreate_by_the_watchdog_while_the_phone_is_asked_is_seen(tmp_path):
    system = FakeSystem()
    Docker(system)

    class SlowTap(FakeTap):
        def ask(self, *asked):
            write(tmp_path, WATCHDOGS_OWN[0](system, 0))
            system.clock += MINUTE
            return super().ask(*asked)

    service, call = recreate(tmp_path, system, SlowTap())
    with pytest.raises(Refused, match="spotify-watchdog recreated the player at"):
        call()
    assert not system.ran("compose")


def test_it_refuses_when_nothing_says_what_the_watchdog_did(tmp_path):
    system = FakeSystem()
    Docker(system)
    service, call = recreate(tmp_path, system)
    (tmp_path / "watchdog.log").unlink()
    with pytest.raises(Refused, match="nothing is recreated"):
        call()
    assert system.commands == []


def rolled_over_late(tmp_path, system):
    """The recreate is in the log that rolled over, and that one is too long
    to be read; the new one has hardly begun."""
    write(tmp_path, ("watchdog.log.1", "2027-01-14 10:00:00,000 INFO poll\n" * 65_000))
    write(tmp_path, log_line(system, 5 * MINUTE, "WARNING RECOVERY: recreating the spotify container only",
                             name="watchdog.log.1"))


def an_impossible_date(tmp_path, system):
    write(tmp_path, ("watchdog.log", "2027-13-45 05:06:07,417 WARNING RECOVERY: recreating the spotify\n"))


@pytest.mark.parametrize("log", [rolled_over_late, an_impossible_date])
def test_a_record_that_cannot_be_read_whole_does_not_say_that_nothing_happened(tmp_path, log):
    """Intent: the review of the hold-off.  Neither the log nor the save that
    was cut short shows the recreate, so the player is left alone."""
    system = FakeSystem()
    Docker(system)
    service, call = recreate(tmp_path, system)
    log(tmp_path, system)
    name, text = save(system, 5 * MINUTE, "watchdog rebuild: stuck flag already set")
    write(tmp_path, (name, text[:40]))
    with pytest.raises(Refused, match="nothing is recreated"):
        call()
    assert system.commands == []


def test_the_saves_alone_decide_when_the_log_cannot_be_read_whole(tmp_path):
    system = FakeSystem()
    Docker(system)
    service, call = recreate(tmp_path, system)
    an_impossible_date(tmp_path, system)
    write(tmp_path, save(system, 60 * MINUTE, "watchdog rebuild: stuck flag already set"))
    assert call()["recreated"] == "spotify"


@pytest.fixture
def paris(monkeypatch):
    with monkeypatch.context() as patch:
        patch.setenv("TZ", "Europe/Paris")
        time.tzset()
        yield
    time.tzset()


@pytest.mark.parametrize("recreated_at", ["2026-10-25T00:30:00+00:00", "2026-10-25T01:30:00+00:00"])
def test_it_holds_off_in_the_hour_that_comes_twice(tmp_path, paris, recreated_at):
    """Intent: the review of the hold-off.  Both of these are 02:30 in the
    log, which gives no offset."""
    at = datetime.fromisoformat(recreated_at).timestamp()
    system = FakeSystem(now=at + 5 * MINUTE)
    Docker(system)
    service, call = recreate(tmp_path, system)
    write(tmp_path, WATCHDOGS_OWN[0](system, 5 * MINUTE))
    assert " 02:30:00,417 WARNING RECOVERY" in (tmp_path / "watchdog.log").read_text()
    with pytest.raises(Refused, match="spotify-watchdog recreated the player at"):
        call()


def test_a_dry_run_says_that_it_would_be_refused(tmp_path):
    system = FakeSystem()
    service, call = recreate(tmp_path, system)
    write(tmp_path, WATCHDOGS_OWN[0](system, MINUTE))
    service.config["dry_run"] = True
    assert "spotify-watchdog recreated the player" in call()["would"]["refuse"]
