"""The gates, on their inputs alone.

Each of these is a sentence from report section 3 turned into a test.  They
run against `ops.spectra_service.gates` directly, with no service and no
machine, because a gate that only holds inside a running service is a gate
nobody can check.
"""
import os
import time

import pytest

from fx import light_ownership
from ops.spectra_service import config as conf
from ops.spectra_service import gates
from ops.spectra_service.errors import Off, Refused


# The master switch.

def test_crew_access_on_is_the_only_on():
    assert gates.crew_access_off_because("on") is None


@pytest.mark.parametrize("state", ["off", "unavailable", "unknown", "", None])
def test_anything_but_on_is_off_including_unreadable(state):
    """An unreachable Home Assistant must never read as permission."""
    reason = gates.crew_access_off_because(state)
    assert reason and "status" in reason
    with pytest.raises(Off):
        gates.require_access(state)


# The House testing switch, judged exactly as data/house-testing/gate.py judges it.

def _state(now, **changes):
    return {"state": "open", "until": now + 3600, "checked": now - 10, **changes}


def test_testing_open_when_every_condition_holds():
    now = 1_800_000_000
    assert gates.judge_testing(_state(now), now, asleep=False) == (True, "open")


def test_testing_closed_when_the_state_is_not_open():
    now = 1_800_000_000
    assert gates.judge_testing(_state(now, state="closed"), now, False)[0] is False


def test_testing_closed_when_the_file_cannot_be_read():
    assert gates.judge_testing(None, 1_800_000_000, False) == (
        False, "the testing state cannot be read")


def test_testing_closed_when_until_has_passed_or_is_not_believable():
    now = 1_800_000_000
    assert gates.judge_testing(_state(now, until=now - 1), now, False)[0] is False
    assert gates.judge_testing(_state(now, until=now + gates.TESTING_LONGEST + 1), now, False)[0] is False


def test_testing_closed_when_the_panel_has_gone_quiet():
    """gate.py's own three minutes, to the second."""
    now = 1_800_000_000
    assert gates.judge_testing(_state(now, checked=now - gates.TESTING_STALE + 1), now, False)[0] is True
    assert gates.judge_testing(_state(now, checked=now - gates.TESTING_STALE), now, False)[0] is False


def test_testing_allows_gate_pys_small_clock_skew_and_no_more():
    now = 1_800_000_000
    assert gates.judge_testing(_state(now, checked=now + gates.TESTING_SKEW), now, False)[0] is True
    assert gates.judge_testing(_state(now, checked=now + gates.TESTING_SKEW + 1), now, False)[0] is False


@pytest.mark.parametrize("asleep", [True, None])
def test_testing_closed_while_the_house_sleeps_or_cannot_be_read(asleep):
    now = 1_800_000_000
    assert gates.judge_testing(_state(now), now, asleep)[0] is False


def test_switch_word_tells_closed_from_unreadable():
    assert gates.switch_word(True, "open") == "open"
    assert gates.switch_word(False, "the testing state cannot be read") == "not read"
    assert gates.switch_word(False, "testing is closed") == "closed: testing is closed"


# The night rule.

@pytest.mark.parametrize("hour,minute,night", [
    (22, 29, False), (22, 30, True), (23, 59, True), (0, 1, True),
    (8, 29, True), (8, 30, False), (12, 0, False)])
def test_the_no_switch_on_window_wraps_midnight(hour, minute, night):
    when = time.struct_time((2026, 12, 24, hour, minute, 0, 3, 358, 0))
    assert gates.in_night(when) is night


def test_a_take_that_would_light_a_dark_room_is_refused_at_night():
    when = time.struct_time((2026, 12, 24, 23, 0, 0, 3, 358, 0))
    with pytest.raises(Refused, match="22:30"):
        gates.require_not_night(when, "taking the room")
    gates.require_not_night(time.struct_time((2026, 12, 24, 12, 0, 0, 3, 358, 0)))


# Order 27.

def test_nothing_makes_a_sound_while_he_sleeps_or_when_it_cannot_be_told():
    with pytest.raises(Refused, match="sleeping"):
        gates.require_awake(True, "music")
    with pytest.raises(Refused, match="cannot be read"):
        gates.require_awake(None, "music")
    gates.require_awake(False, "music")


# A secret's file: `read_plain(private=True)`, which both token files are read through.

def _secret(tmp_path, mode):
    path = tmp_path / "token"
    path.write_text("correct-horse-battery-staple\n")
    path.chmod(mode)
    return str(path)


@pytest.mark.parametrize("mode", [0o600, 0o400, 0o700], ids=oct)
def test_a_secret_file_no_other_account_may_open_is_read(tmp_path, mode):
    assert gates.read_plain(_secret(tmp_path, mode), private=True) == (
        "correct-horse-battery-staple\n")


@pytest.mark.parametrize("mode", [0o644, 0o640, 0o604, 0o620, 0o602, 0o660], ids=oct)
def test_a_secret_file_another_account_may_open_is_refused(tmp_path, mode):
    """A follow-up to the review of #637: mode 600 on a token file was written down
    and not held.  Any group or other bit, read or write, is refused, and
    an ordinary read of the same file is unchanged."""
    path = _secret(tmp_path, mode)
    with pytest.raises(gates.NotPrivate, match=rf"\(mode {mode:o}\); it must be mode 600"):
        gates.read_plain(path, private=True)
    assert gates.read_plain(path) == "correct-horse-battery-staple\n"


def test_a_secret_file_another_account_owns_is_refused(tmp_path, monkeypatch):
    """A follow-up to the review of #637: a file the service's own account does not
    own is someone else's choice of secret.  The service is made to run as
    the next uid along, since a test cannot hand the file to another."""
    path = _secret(tmp_path, 0o600)
    owner = os.stat(path).st_uid
    monkeypatch.setattr(gates.os, "getuid", lambda: owner + 1)
    with pytest.raises(gates.NotPrivate, match="belongs to another account"):
        gates.read_plain(path, private=True)


# The held-deploy list.

def test_a_held_list_that_cannot_be_read_refuses_every_deploy(tmp_path):
    """A broken list is not an empty list: it stops deploys, not permits them."""
    (tmp_path / "storage" / "spectra").mkdir(parents=True)
    (tmp_path / "storage" / "spectra" / "held_deploys.json").write_text("{not json")
    with pytest.raises(Refused, match="cannot be read"):
        gates.held_deploys(str(tmp_path), "storage/spectra/held_deploys.json")


def test_an_absent_held_list_holds_nothing(tmp_path):
    assert gates.held_deploys(str(tmp_path), "storage/spectra/held_deploys.json") == {}


def test_a_held_commit_matches_in_either_direction():
    held = {"60f7d44": "waiting on his room check"}
    assert gates.held_because(held, "60f7d4401122334455") is not None
    assert gates.held_because({"60f7d4401122334455": "no"}, "60f7d44") is not None
    assert gates.held_because(held, "c931c387") is None


def test_a_held_pull_request_is_matched_by_number():
    assert gates.held_because({"#583": "his call"}, "abcdef1234", pr=583) is not None
    assert gates.held_because({"#583": "his call"}, "abcdef1234", pr=582) is None


# The room.

def test_two_writers_is_refused_and_an_unreadable_room_is_too():
    with pytest.raises(Refused, match="cannot be read"):
        gates.require_room_safe(None, {"state": "live"})
    with pytest.raises(Refused, match="live"):
        gates.require_room_safe({"owner": "released"}, {"state": "live"})
    gates.require_room_safe({"owner": "spectra"}, {"state": "live"})


def test_a_handover_part_way_through_is_not_a_room_to_touch():
    """A record naming a handover in flight, spelt as
    `fx.light_ownership.HANDING_OVER` spells it, refuses a room verb whatever
    liveness answers, `dark` included."""
    in_flight = {"owner": light_ownership.HANDING_OVER,
                 "handover": {"from": "released", "to": "spectra", "step": "quiescing"}}
    with pytest.raises(Refused, match="handover is part way through"):
        gates.require_room_safe(in_flight, {"state": "dark"})


def test_a_handover_block_is_in_flight_whatever_the_owner_word():
    with pytest.raises(Refused, match="handover is part way through"):
        gates.require_room_safe({"owner": "spectra", "handover": {"step": "activating"}},
                                {"state": "live"})


def test_the_service_spells_the_owners_as_the_record_does():
    """The service is installed apart from the app and cannot import the
    record's module, so it keeps its own copy of the words."""
    assert gates.HANDING_OVER == light_ownership.HANDING_OVER
    assert gates.ENGINE == light_ownership.ENGINE


# The engine switch: the ownership record's own rules, judged before asking.

def _record(owner, switch, handover=None):
    return {"owner": owner, "switch": switch, "handover": handover}


@pytest.mark.parametrize("owner", ["spectra", "released"])
def test_a_stand_down_takes_a_counter_newer_than_the_records(owner):
    assert gates.switch_refused(_record(owner, 3), 4, coming_back=False) is None
    assert "not newer" in gates.switch_refused(_record(owner, 3), 3, coming_back=False)
    assert "not newer" in gates.switch_refused(_record(owner, 3), 2, coming_back=False)


def test_a_repeated_stand_down_at_the_engines_own_counter_is_accepted():
    """fx/light_ownership.yield_to_engine accepts the same counter while
    engine already holds, so a switch that lost the reply can ask again."""
    assert gates.switch_refused(_record(light_ownership.ENGINE, 5), 5, coming_back=False) is None
    assert "not newer" in gates.switch_refused(_record(light_ownership.ENGINE, 5), 4,
                                               coming_back=False)


def test_a_come_back_takes_exactly_the_records_counter_from_engine():
    engine = _record(light_ownership.ENGINE, 5)
    assert gates.switch_refused(engine, 5, coming_back=True) is None
    assert "counter 5, not 6" in gates.switch_refused(engine, 6, coming_back=True)
    assert "counter 5, not 4" in gates.switch_refused(engine, 4, coming_back=True)


@pytest.mark.parametrize("owner", ["spectra", "released"])
def test_there_is_nothing_to_come_back_from_unless_engine_holds(owner):
    assert "nothing to come back from" in gates.switch_refused(_record(owner, 5), 5,
                                                               coming_back=True)


@pytest.mark.parametrize("coming_back", [False, True])
def test_neither_call_goes_while_a_handover_is_in_flight(coming_back):
    in_flight = _record(light_ownership.HANDING_OVER, 5, {"from": "engine", "to": "spectra"})
    assert "handover" in gates.switch_refused(in_flight, 6 - coming_back, coming_back)
    block_only = _record(light_ownership.ENGINE, 5, {"step": "activating"})
    assert "handover" in gates.switch_refused(block_only, 6 - coming_back, coming_back)


@pytest.mark.parametrize("ownership", [None, {}, {"owner": ""}])
def test_an_unreadable_owner_refuses_both_calls(ownership):
    for coming_back in (False, True):
        assert "cannot be read" in gates.switch_refused(ownership, 5, coming_back)


@pytest.mark.parametrize("counter", ["5", 5.0, None, True])
def test_an_unreadable_counter_refuses_both_calls(counter):
    for coming_back in (False, True):
        assert "counter cannot be read" in gates.switch_refused(
            _record(light_ownership.ENGINE, counter), 5, coming_back)


def test_the_night_window_is_the_one_the_safety_rules_name():
    assert conf.NIGHT_START == (22, 30)
    assert conf.NIGHT_END == (8, 30)
