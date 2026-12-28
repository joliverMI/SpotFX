"""THE HOUSE'S SLEEP SIGNAL as the Light Show reads it (spectra/services/
house_sleep.py): input_boolean.sleeping, read through its own refresh with
Home Assistant's answer as ha_client.get_state returns it. DJ's review of
PR 634 asked for it, unreadable counting as asleep. No live access."""
from __future__ import annotations

import asyncio

import pytest

from spectra.services import ha_client, house_sleep


def _answer(state=None, *, status=ha_client.STATUS_SENT, detail=""):
    async def read(entity_id):
        assert entity_id == "input_boolean.sleeping"
        return ha_client.HAEntityState(status=status, http_status=200 if state else None,
                                       detail=detail, state=state)
    return read


def _refresh(read):
    return asyncio.run(house_sleep.refresh(read=read))


@pytest.mark.parametrize("state, said", [("off", None), ("on", "the house is asleep")])
def test_a_fresh_reading_says_whether_the_house_is_asleep(state, said):
    _refresh(_answer(state))
    assert house_sleep.asleep() == said


def test_no_reading_yet_counts_as_asleep():
    assert house_sleep.asleep() == "the house's sleep signal has not been read yet"


def test_a_failed_read_counts_as_asleep_and_says_why():
    detail = ("Home Assistant could not be reached for input_boolean.sleeping "
              "(ConnectError)")
    _refresh(_answer(status=ha_client.STATUS_FAILED, detail=detail))
    assert house_sleep.asleep() == f"the house's sleep signal cannot be read ({detail})"


def test_a_state_neither_on_nor_off_counts_as_asleep():
    _refresh(_answer("unavailable"))
    assert house_sleep.asleep() == ("the house's sleep signal cannot be read "
                                    "(input_boolean.sleeping reads 'unavailable')")


def test_a_reading_gone_stale_counts_as_asleep(monkeypatch):
    clock = {"t": 1_000.0}
    monkeypatch.setattr(house_sleep, "_clock", lambda: clock["t"])
    _refresh(_answer("off"))
    clock["t"] += house_sleep.STALE_S
    assert house_sleep.asleep() is None
    clock["t"] += 1.0
    assert house_sleep.asleep() == "the house's sleep signal has not been read lately"
