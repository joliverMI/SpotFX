"""`music spotify-recreate`, against a stand-in docker.

Intent, all of it from the ask this call was fixed for: the call recreates
the player's container and answers `recreated` only when it did.  The runbook
adds the order: the player's state is saved before the container goes.
"""
import json

import pytest

from ops.spectra_service import verbs
from ops.spectra_service.errors import Context, Failed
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


def recreate(tmp_path, system):
    service = build_service(tmp_path, system=system, tap=FakeTap())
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
    assert "play is not pressed" in answer["not_done"]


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
