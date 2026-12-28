"""The gates, on their inputs alone.

Each of these is a sentence from report section 3 turned into a test.  They
run against `ops.spectra_service.gates` directly, with no service and no
machine, because a gate that only holds inside a running service is a gate
nobody can check.
"""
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
    """A review of this check found it: the record spells a handover in
    flight the way `fx.light_ownership.HANDING_OVER` does, and the check once
    compared it with another spelling, so a liveness read of `dark` let a
    room verb through in the middle of a handover."""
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


def test_the_night_window_is_the_one_the_safety_rules_name():
    assert conf.NIGHT_START == (22, 30)
    assert conf.NIGHT_END == (8, 30)
