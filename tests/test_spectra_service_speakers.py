"""The speaker server restarted, on a snapserver that forgets everything.

Intent, from the ask: the speaker restart saves and restores volume, mute and
group, and refuses when it cannot read them.
"""
import copy
import os
import pathlib
import re

import pytest

from ops.spectra_service import speakers, verbs
from ops.spectra_service.errors import Context, Failed, Refused
from ops.spectra_service.system import Result
from tests.spectra_service_fakes import FakeTap, SpeakerSystem, build_service


@pytest.fixture
def system():
    return SpeakerSystem([
        {"stream": "Spotify", "muted": False, "speakers": {
            "shelf": {"name": "Shelf", "percent": 34, "muted": False},
            "desk": {"name": "Desk", "percent": 18, "muted": True}}},
        {"stream": "TTS", "muted": True, "speakers": {
            "hall": {"name": "Hall", "percent": 55, "muted": False, "returns": 9},
            "porch": {"name": "Porch", "percent": 71, "muted": False}}},
        {"stream": "Spotify", "muted": False, "speakers": {
            "attic": {"name": "Attic", "percent": 12, "muted": False, "connected": False}}}])


@pytest.fixture
def service(system, tmp_path):
    return build_service(tmp_path, system=system, tap=FakeTap())


def restart(service, dry=False, **more):
    return verbs.music(service, Context("infinitary", "SPEC-12", dry=dry), {"do": "snapserver-restart", **more})


def heard(system):
    return {name: (speaker["percent"], speaker["muted"]) for name, speaker in system.speakers.items()}


def test_every_volume_mute_and_group_is_as_it_was(system, service):
    before = copy.deepcopy((heard(system), system.together()))
    answer = restart(service)
    assert (heard(system), system.together()) == before
    assert answer["restored"] == answer["clients"] == 5 and "warning" not in answer


def test_a_speaker_that_was_off_and_is_forgotten_is_not_counted_and_is_warned_of(system, service):
    """Nothing can be set on it now, and it comes back at the server's own volume."""
    system.speakers["attic"]["saved"] = False
    answer = restart(service)
    assert (answer["clients"], answer["restored"]) == (5, 4)
    assert "may be loud: Attic" in answer["warning"]


def test_a_speaker_is_not_left_loud_while_another_is_still_away(system, service):
    """Hall takes 9 s to come back; the others are quiet again long before."""
    seen = {}
    looks = system.sleep

    def sleep(seconds):
        looks(seconds)
        if system.clock >= system.up_at + 2:
            seen.setdefault("others", heard(system)["shelf"])

    system.sleep = sleep
    restart(service)
    assert seen["others"] == (34, False)


def without_one_volume(status):
    del status["groups"][0]["clients"][1]["config"]["volume"]["percent"]
    return lambda: status


@pytest.mark.parametrize("unreadable", [
    lambda system: system.mute.add("Server.GetStatus"),
    lambda system: setattr(system, "up_at", system.clock + 3600),
    lambda system: setattr(system, "status", without_one_volume(system.status())),
])
def test_nothing_is_restarted_when_the_settings_cannot_be_read(system, service, unreadable):
    """An error answer, no answer, and an answer that leaves out one volume."""
    unreadable(system)
    with pytest.raises(Refused, match="nothing was restarted"):
        restart(service)
    assert system.commands == [] and service.tap.asked == []


def test_settings_lost_while_the_phone_was_asked_still_stop_the_restart(system, service, monkeypatch):
    ask = service.tap.ask
    monkeypatch.setattr(service.tap, "ask", lambda *a, **k: (ask(*a, **k), system.mute.add("Server.GetStatus")))
    with pytest.raises(Refused, match="nothing was restarted"):
        restart(service)
    assert system.commands == []


def test_a_speaker_that_does_not_come_back_is_named_and_the_settings_are_kept(system, service):
    system.speakers["porch"]["returns"] = None
    with pytest.raises(Failed, match="Porch: not back") as failed:
        restart(service)
    assert "Shelf" not in str(failed.value)
    run = service.records.load_run(str(failed.value).split("Run ")[1].split()[0])
    assert {"name": "Porch", "percent": 71, "muted": False} in run["before"][1]["speakers"]
    assert (run["before"][1]["stream"], run["before"][1]["muted"]) == ("TTS", True)


class Killed(BaseException):
    """The service's process ends here: nothing after it is run."""


@pytest.mark.parametrize("ends", ["failed", "killed"])
def test_a_second_restart_never_keeps_the_volumes_the_first_one_left(system, service, monkeypatch, ends):
    """Intent: the review of the speaker restart.  The retry would read the
    server's own full volume and save it as the one from before."""
    system.mute.add("Client.SetVolume")
    if ends == "killed":
        def killed(*_):
            raise Killed
        monkeypatch.setattr(speakers, "put_back", killed)
    with pytest.raises((Failed, Killed)):
        restart(service)
    monkeypatch.undo()
    system.mute.clear()
    system.clock += 60
    assert heard(system)["shelf"] == (100, False)
    done, asked = list(system.commands), list(service.tap.asked)
    [run] = service.records.list_runs()
    with pytest.raises(Refused, match=f"--run {run}"):
        restart(service)
    with pytest.raises(Refused, match="nothing was restarted"):
        restart(service, run="r-0")
    assert (system.commands, service.tap.asked) == (done, asked)
    assert service.records.list_runs() == [run]


def test_once_the_speakers_are_right_the_server_is_restarted_again(system, service):
    """Intent: the same review.  What is refused has a way out, and a restart
    that puts everything back leaves nothing open."""
    system.mute.add("Client.SetVolume")
    with pytest.raises(Failed):
        restart(service)
    system.mute.clear()
    system.speakers["shelf"].update(percent=30, muted=False)
    [run] = service.records.list_runs()
    assert restart(service, run=run)["restored"] == 5
    assert heard(system)["shelf"] == (30, False)
    assert restart(service)["restored"] == 5


@pytest.mark.parametrize("spoil", [
    lambda path: path.write_text(""),
    lambda path: path.write_text("{}"),
    lambda path: path.write_text("[]"),
    lambda path: path.write_text('{"run": null}'),
    lambda path: path.mkdir(),
], ids=["empty", "no-run", "not-an-object", "null-run", "cannot-be-opened"])
def test_an_open_run_file_that_cannot_be_read_stops_the_restart_and_names_itself(system, service, spoil):
    """Intent: the review of the second-restart refusal.  Naming a run cannot
    clear a file that names none, so the refusal says which file to delete."""
    path = pathlib.Path(service.config["state_dir"]) / "speakers-open-run.json"
    spoil(path)
    for named in ({}, {"run": "r-0"}):
        with pytest.raises(Refused, match=f"delete `{re.escape(str(path))}`"):
            restart(service, **named)
    assert system.commands == [] and service.tap.asked == []
    path.rmdir() if path.is_dir() else path.unlink()
    assert restart(service)["restored"] == 5


@pytest.mark.parametrize("command_fails", [False, True])
def test_an_open_run_that_cannot_be_removed_does_not_fail_the_restart(system, service, monkeypatch, command_fails):
    """Intent: the same review.  Every speaker is back, so the answer says what
    happened, and what stands in the way of the next restart."""
    remove = os.remove

    def refused(path):
        if str(path).endswith("speakers-open-run.json"):
            raise PermissionError(13, "Permission denied")
        remove(path)
    monkeypatch.setattr(os, "remove", refused)
    if command_fails:
        system.reply(["docker", "restart"], Result(124, "", "timed out after 300s"))
        with pytest.raises(Failed, match="would not restart.*could not be removed") as failed:
            restart(service)
        said = str(failed.value)
    else:
        answer = restart(service)
        assert answer["restored"] == 5
        said = answer["warning"]
    [run] = service.records.list_runs()
    assert f"--run {run}" in said and "speakers-open-run.json" in said
    monkeypatch.undo()
    with pytest.raises(Refused, match=f"--run {run}"):
        restart(service)


def test_a_restart_that_failed_while_the_phone_was_asked_stops_this_one(system, service, monkeypatch):
    """Intent: the same review.  Two were asked for, and both waited for a yes."""
    ask = service.tap.ask

    def meanwhile(*a, **k):
        monkeypatch.setattr(service.tap, "ask", ask)
        system.mute.add("Client.SetVolume")
        with pytest.raises(Failed):
            restart(service)
        system.mute.clear()
        return ask(*a, **k)
    monkeypatch.setattr(service.tap, "ask", meanwhile)
    with pytest.raises(Refused, match="did not put every speaker back"):
        restart(service)
    assert system.commands.count(["docker", "restart", "snapserver"]) == 1


def test_a_volume_the_server_will_not_take_is_never_counted_as_restored(system, service):
    """It answers 200 to a call it refuses."""
    system.mute.add("Client.SetVolume")
    with pytest.raises(Failed, match="Shelf: percent"):
        restart(service)


def test_a_volume_somebody_turns_meanwhile_is_left_alone(system, service):
    """Porch never returns, so the wait goes on for its whole minute."""
    system.speakers["porch"]["returns"] = None
    looks = system.sleep

    def sleep(seconds):
        looks(seconds)
        if system.clock >= system.up_at + 20:
            system.speakers["shelf"]["percent"] = 40

    system.sleep = sleep
    with pytest.raises(Failed) as failed:
        restart(service)
    assert system.speakers["shelf"]["percent"] == 40
    assert "Shelf" not in str(failed.value)


def test_a_restart_that_reports_a_failure_still_gets_its_volumes_back(system, service):
    system.reply(["docker", "restart"], Result(124, "", "timed out after 300s"))
    with pytest.raises(Failed, match="would not restart"):
        restart(service)
    assert heard(system)["shelf"] == (34, False)


def test_a_dry_run_says_when_it_would_refuse(system, service):
    assert restart(service, dry=True)["would"] == {"music": "snapserver-restart"}
    system.mute.add("Server.GetStatus")
    assert restart(service, dry=True)["would"] == {"refuse": speakers.CANNOT}
