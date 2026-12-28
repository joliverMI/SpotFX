"""THE SWITCH'S TOKEN — stand-down and come-back need a shared secret.

Intent (the review of the stand-down change, section 2): stand-down and
come-back require the same bearer header the night-run routes use, read from
`SPECTRA_SWITCH_TOKEN`; a call without it changes nothing and tells nobody,
and the presented value is never logged. The release route stays without a
token: it is the panic handle.

Over HTTP, so the header is read the way a real caller sends it. The take's
sides and River are the fakes `tests/test_engine_owner.py` owns; the token
here is a test fixture, not his.
"""
from __future__ import annotations

import logging

import pytest
from fastapi.testclient import TestClient

from fx import light_ownership as lo
from spectra.app import create_app
from tests.test_engine_owner import SWITCH_AUTH, SWITCH_TOKEN, _engine
from tests.test_engine_owner import river, sides  # noqa: F401

WRONG = "a-wrong-token-not-his"

#: Each route, the owner it is called from, and a body it would act on.
CALLS = {
    "stand-down": (lo.SPECTRA, {"switch": 4}),
    "come-back": (lo.ENGINE, {"switch": 3, "other_side_stopped": True}),
}


def _from(owner: str) -> None:
    if owner == lo.ENGINE:
        _engine(switch=3)
    else:
        lo._save(lo.OwnershipRecord(owner=owner, switch=3))


def _post(route: str, headers: dict):
    owner, body = CALLS[route]
    _from(owner)
    return TestClient(create_app()).post(f"/api/ownership/{route}",
                                         json=body, headers=headers)


@pytest.mark.parametrize("authorization", [
    None, f"Bearer {WRONG}", SWITCH_TOKEN, f"Basic {SWITCH_TOKEN}",
    "Bearer ", f"Bearer {WRONG}\u00e9".encode("latin-1")])
@pytest.mark.parametrize("route", sorted(CALLS))
def test_a_call_without_the_switch_token_is_401_and_changes_nothing(
        sides, river, caplog, route, authorization):
    headers = {} if authorization is None else {"Authorization": authorization}
    with caplog.at_level(logging.DEBUG):
        answer = _post(route, headers)
    owner, _ = CALLS[route]
    assert answer.status_code == 401
    assert (lo.load().owner, lo.load().switch) == (owner, 3)
    assert (sides, river) == ([], [])
    assert WRONG not in caplog.text


@pytest.mark.parametrize("route", sorted(CALLS))
def test_an_unset_token_shuts_both_routes(sides, river, monkeypatch, route):
    monkeypatch.delenv("SPECTRA_SWITCH_TOKEN", raising=False)
    answer = _post(route, {"Authorization": SWITCH_AUTH})
    assert answer.status_code == 401
    assert (sides, river) == ([], [])


def test_stand_down_with_the_token_records_engine(sides, river):
    answer = _post("stand-down", {"Authorization": SWITCH_AUTH})
    # No drawing stack runs here, so the report may find the room's config
    # missing (207); the record is what the token let through.
    assert answer.status_code in (200, 207)
    assert (lo.load().owner, lo.load().switch) == (lo.ENGINE, 4)


def test_come_back_with_the_token_runs_the_take(sides, river):
    answer = _post("come-back", {"Authorization": SWITCH_AUTH})
    assert answer.status_code == 200
    assert (lo.load().owner, lo.load().switch) == (lo.SPECTRA, 3)
    assert (sides, river) == (["activate"], ["pre_take"])


def test_release_needs_no_token(river, monkeypatch):
    monkeypatch.setenv("SPECTRA_SWITCH_TOKEN", SWITCH_TOKEN)
    lo._save(lo.OwnershipRecord(owner=lo.SPECTRA, switch=3))
    answer = TestClient(create_app()).post("/api/ownership/release")
    assert answer.status_code == 200
    assert lo.load().owner == lo.RELEASED
