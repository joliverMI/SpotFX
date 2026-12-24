"""Emergency fix mode: the window, its four closers, and the one command.

Report section 4 as he decided it: his tap only, 2 hours by default, 8 at
most, self-closing, a phone message at close carrying the command count and
the storage diff.
"""
import json
import os

import pytest

from ops.spectra_service import emergency
from ops.spectra_service.errors import Context, Refused
from ops.spectra_service.system import Result
from tests.spectra_service_fakes import FakeHA, FakeSystem, FakeTap, build_service, write_testing


def ctx(task="SPEC-41", dry=False):
    return Context("infinitary", task, dry=dry)


def test_the_window_defaults_to_two_hours_and_is_capped_at_eight(tmp_path):
    system, tap = FakeSystem(), FakeTap()
    service = build_service(tmp_path, system=system, tap=tap)
    answer = emergency.open_window(service, ctx(), {"reason": "a heavier fix"})
    assert answer["hours"] == 2.0
    emergency.close_window(service, ctx(), {})
    with pytest.raises(Refused, match="between 0 and 8 hours"):
        emergency.open_window(service, ctx(), {"hours": 9, "reason": "too long"})


def test_only_his_tap_opens_a_window(tmp_path):
    """Never the testing switch, never a panel approval, never a typed yes."""
    system, tap = FakeSystem(), FakeTap(allow="refuse")
    service = build_service(tmp_path, system=system, tap=tap)
    write_testing(service)                      # open: it changes nothing here
    with pytest.raises(Refused):
        emergency.open_window(service, ctx(), {"reason": "a heavier fix"})
    assert tap.asked and system.commands == []


def test_a_window_says_why_and_that_reason_reaches_his_phone(tmp_path):
    system, tap = FakeSystem(), FakeTap()
    service = build_service(tmp_path, system=system, tap=tap)
    with pytest.raises(Refused, match="say why"):
        emergency.open_window(service, ctx(), {})
    emergency.open_window(service, ctx(), {"reason": "the render plane is wedged"})
    assert "the render plane is wedged" in tap.asked[0][1]


def test_the_time_cap_is_set_before_the_runner_starts(tmp_path):
    """A crash of this service between the two would otherwise leave an
    uncapped runner, which is the one failure the cap exists to prevent."""
    system, tap = FakeSystem(), FakeTap()
    service = build_service(tmp_path, system=system, tap=tap)
    emergency.open_window(service, ctx(), {"hours": 1, "reason": "a fix"})
    order = [argv for argv in system.commands if "set-property" in argv or argv[-2:] == ["start", service.config["emergency_unit"]]]
    assert "set-property" in order[0]
    assert "RuntimeMaxSec=3600" in " ".join(order[0])


def test_a_cap_that_cannot_be_set_means_no_window_at_all(tmp_path):
    system, tap = FakeSystem(), FakeTap()
    system.reply(["systemctl", "--user", "set-property"], Result(1, "", "no"))
    service = build_service(tmp_path, system=system, tap=tap)
    with pytest.raises(Exception, match="time cap"):
        emergency.open_window(service, ctx(), {"reason": "a fix"})
    assert not system.ran("start", service.config["emergency_unit"])
    assert emergency.read_window(service) is None


def test_a_systemd_run_backstop_is_armed_as_the_second_belt(tmp_path):
    system, tap = FakeSystem(), FakeTap()
    service = build_service(tmp_path, system=system, tap=tap)
    emergency.open_window(service, ctx(), {"hours": 2, "reason": "a fix"})
    assert system.ran("systemd-run", "--on-active=7200")


def test_two_windows_do_not_overlap(tmp_path):
    system, tap = FakeSystem(), FakeTap()
    service = build_service(tmp_path, system=system, tap=tap)
    emergency.open_window(service, ctx(), {"reason": "a fix"})
    with pytest.raises(Refused, match="already open"):
        emergency.open_window(service, ctx(), {"reason": "another"})


def test_a_window_whose_deadline_passed_is_not_open(tmp_path):
    system, tap = FakeSystem(), FakeTap()
    service = build_service(tmp_path, system=system, tap=tap)
    emergency.open_window(service, ctx(), {"hours": 1, "reason": "a fix"})
    assert emergency.read_window(service) is not None
    system.clock += 3601
    assert emergency.read_window(service) is None
    assert emergency.expired_window(service) is not None


def test_a_lapsed_window_is_closed_on_the_next_call_of_any_kind(tmp_path):
    system, tap = FakeSystem(), FakeTap()
    service = build_service(tmp_path, system=system, tap=tap)
    emergency.open_window(service, ctx(), {"hours": 1, "reason": "a fix"})
    system.clock += 3601
    closed = emergency.close_if_expired(service, ctx())
    assert closed["closed"] is True
    assert system.ran("stop", service.config["emergency_unit"])


def test_closing_needs_no_tap_and_messages_his_phone_with_the_diff(tmp_path):
    system, tap = FakeSystem(), FakeTap()
    service = build_service(tmp_path, system=system, tap=tap)
    scenes = os.path.join(service.config["repo"], "storage/spectra/scenes.json")
    with open(scenes, "w") as file:
        json.dump({"scenes": []}, file)
    emergency.open_window(service, ctx(), {"hours": 2, "reason": "a fix"})
    asked_to_open = len(tap.asked)
    with open(scenes, "w") as file:
        json.dump({"scenes": [1]}, file)
    answer = emergency.close_window(service, ctx(), {})
    assert len(tap.asked) == asked_to_open          # closing never asks
    assert answer["diff"]["changed"] == ["storage/spectra/scenes.json"]
    assert tap.messages and "commands recorded" in tap.messages[0]
    assert "1 stored files changed" in tap.messages[0]


def test_closing_with_no_window_says_so_rather_than_failing(tmp_path):
    service = build_service(tmp_path, tap=FakeTap())
    assert emergency.close_window(service, ctx(), {}) == {"closed": False, "why": "no window is open"}


# emergency run: option C, the first resort.

def test_emergency_run_is_his_tap_every_time(tmp_path):
    system, tap = FakeSystem(), FakeTap(allow="refuse")
    service = build_service(tmp_path, system=system, tap=tap)
    write_testing(service)
    with pytest.raises(Refused):
        emergency.run_one(service, ctx(), {"command": "git status"})
    assert system.commands == []


@pytest.mark.parametrize("command", [
    "cat /home/javi/SpotFX/.env",
    "cat ~/.config/anthropic/api-key",
    "git push origin master",
    "cat storage/spectra/fx-live/config.json",
    "rm -rf storage",
    "systemctl --user edit spectra",
])
def test_the_deny_list_catches_the_plain_forms(tmp_path, command):
    system, tap = FakeSystem(), FakeTap()
    service = build_service(tmp_path, system=system, tap=tap)
    with pytest.raises(Refused, match="deny-list"):
        emergency.run_one(service, ctx(), {"command": command})
    assert system.commands == [] and tap.asked == []


def test_one_command_is_recorded_with_its_code(tmp_path):
    system, tap = FakeSystem(), FakeTap()
    system.reply(["git", "status"], Result(0, "clean\n"))
    service = build_service(tmp_path, system=system, tap=tap)
    answer = emergency.run_one(service, ctx(), {"command": "git status"})
    assert answer["code"] == 0 and "clean" in answer["out"]
    recorded = open(emergency.commands_log(service)).read()
    assert "git status" in recorded and "code=0" in recorded


def test_the_command_record_hides_a_key_shaped_argument(tmp_path):
    system, tap = FakeSystem(), FakeTap()
    service = build_service(tmp_path, system=system, tap=tap)
    emergency.run_one(service, ctx(), {
        "command": "curl -H Authorization:Bearer-eyJhbGciOiJIUzI1NiJ9.aaaaaaaaaaaa.bbbbbbbbbbbb x"})
    assert "eyJhbGciOiJIUzI1NiJ9" not in open(emergency.commands_log(service)).read()


def test_the_closing_message_counts_the_commands_the_window_recorded(tmp_path):
    system, tap = FakeSystem(), FakeTap()
    service = build_service(tmp_path, system=system, tap=tap)
    emergency.open_window(service, ctx(), {"hours": 2, "reason": "a fix"})
    system.clock += 60
    emergency.run_one(service, ctx(), {"command": "git status"})
    emergency.run_one(service, ctx(), {"command": "ls"})
    answer = emergency.close_window(service, ctx(), {})
    assert answer["commands"] == 2


def test_emergency_status_reads_without_any_gate(tmp_path):
    service = build_service(tmp_path, ha=FakeHA({}), tap=FakeTap())
    assert emergency.handle(service, ctx(), {"do": "status"})["open"] is False


def test_emergency_has_a_dry_run_for_open_close_and_run(tmp_path):
    system, tap = FakeSystem(), FakeTap()
    service = build_service(tmp_path, system=system, tap=tap, dry_run=True)
    for request_ in ({"do": "open", "reason": "a fix"}, {"do": "run", "command": "git status"}):
        answer = emergency.handle(service, ctx(dry=True), request_)
        assert answer["dry_run"] is True
    assert system.commands == [] and tap.asked == []
