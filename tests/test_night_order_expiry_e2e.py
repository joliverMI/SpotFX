"""THE NIGHT ORDER'S EXPIRY (HOUS-292-1), END TO END — the gate chain
proven with a real `start()`/`would_start()` call, River's window stubbed
exactly as `tests/test_night_run.py`'s sibling files leave it, and the
owned-room flow in the style of `tests/test_selftake_dark_e2e.py`: real
gates, real records, every device/camera/River seam stubbed rather than a
real render pipeline underneath it.

WHAT THIS FILE PROVES THAT `tests/test_night_order_expiry.py` DOES NOT:

  * a STALE declaration declines through the real `start()` and sends no
    `window_open` at all — the gate fires before the window is ever
    touched, not merely before the instrument check;
  * a SPENT declaration does not run again inside the one window it
    covers, once a real run has gone to completion on it;
  * a `not_owned` or `no_instrument` decline leaves the declaration
    UNSPENT, so a later try in the same window can still run;
  * an OWNED room's night opens the window, measures its one declared
    item, builds the honest exit report, closes the window — and never
    sends `pre_take` or `released`, because a room SPECTRA already holds
    is never taken or released by this seam at all.

NOTHING HERE TOUCHES HIS ROOM: the ownership record and every night store
are repointed exactly as `tests/test_night_run.py` repoints them
(`tests/conftest.py`'s autouse `_isolated_night_run` does the per-test
isolation); every device listing is empty; River's endpoint is never a
real socket — `pretake_ping._post` is replaced, the same seam
`tests/test_pretake_ping.py` drives with `httpx.MockTransport`, here with a
plain recorder so the EVENT WORD each call carried is the thing under
test."""
from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from typing import Optional

import pytest

from conftest import measuring_session
from fx import light_ownership as lo
from spectra.services import (capture_queue, capture_runs, mapping_refusals,
                              night_run, night_window, pretake_ping)

_ORIGINAL_OWNERSHIP_FILE = lo.OWNERSHIP_FILE


def _run(coro):
    return asyncio.run(coro)


@pytest.fixture(autouse=True)
def _own_file(tmp_path):
    lo.OWNERSHIP_FILE = tmp_path / "ownership.json"
    yield
    lo.OWNERSHIP_FILE = _ORIGINAL_OWNERSHIP_FILE


def _owner(owner):
    lo._save(lo.OwnershipRecord(owner=owner))


ITEMS = [{"kind": "map", "room_id": "lounge", "label": "lounge blocks"}]
EVENT = {"event": "sleep-window-start", "ts": "2026-12-23T01:00:00Z",
         "source": "home-assistant"}


def _fits(monkeypatch, *, total=30.0, window=9999.0):
    async def price(items, now=None):
        return {"items": [{"name": i.name, "seconds": total} for i in items],
                "total_seconds": total, "window_seconds": window,
                "planned_end": time.time() + window,
                "planned_end_label": night_run.PLANNED_END_LABEL}
    monkeypatch.setattr(night_run, "price_items", price)


def _one_item_measured(monkeypatch):
    """`capture_queue.run_queue`, faked to MEASURE the one declared item —
    one `ItemOutcome` landed `ok` — rather than doing nothing at all, so
    the night's own queue record says something measured happened."""
    async def run_queue(items, *, label="", run=None, save=None, guard=None):
        item = items[0]
        outcome = capture_queue.ItemOutcome(
            index=0, name=item.name, kind=item.kind, room_id=item.room_id,
            status=capture_runs.STATUS_OK, detail="measured",
            attempts=1, seconds=1.0)
        run.outcomes = [outcome]
        run.finished_at = time.time()
        if save:
            save(run)
        return run
    monkeypatch.setattr(capture_queue, "run_queue", run_queue)


def _empty_devices(monkeypatch):
    async def listing():
        return []

    async def live():
        return []
    monkeypatch.setattr(night_run, "_device_listing", listing)
    monkeypatch.setattr(night_run, "_live_devices", live)
    monkeypatch.setattr(night_run, "run_fixture_rows",
                        lambda items, entries: [])


def _no_hold_to_close(monkeypatch):
    async def close_hold():
        return {"reverted": True}
    from spectra.services import flare_preview_hold
    monkeypatch.setattr(flare_preview_hold, "close_hold", close_hold)


# ── RIVER'S WIRE, STUBBED AT THE SAME SEAM `test_pretake_ping.py` DRIVES ───

@dataclass
class _FakeRiver:
    """Records the EVENT WORD of every POST `pretake_ping._post` would have
    sent, and answers every one of them as a landed, acted-on 200 — the
    event word is what this file's `pre_take`/`released` assertions read,
    never a real socket."""
    events: list = field(default_factory=list)

    async def __call__(self, url, room_id, at_ms, *, client=None,
                       event=pretake_ping.EVENT_PRE_TAKE):
        self.events.append(event)
        return pretake_ping._Answer(
            pretake_ping.STATUS_SENT, 200,
            "River acted", captured=True, elapsed_s=0.01,
            river_result="ok")


def _river(monkeypatch) -> _FakeRiver:
    river = _FakeRiver()
    monkeypatch.setenv("SPECTRA_PRETAKE_URL", "http://river.test:8098/event")
    monkeypatch.setattr(pretake_ping, "_post", river)

    async def wait_for_fixtures(*, device_ids=None):
        from spectra.services import sconce_wait
        return sconce_wait.WaitResult(resolved=True, detail="all answered",
                                      watched=[], up=[])
    from spectra.services import sconce_wait
    monkeypatch.setattr(sconce_wait, "wait_for_fixtures", wait_for_fixtures)
    return river


# ── THE OWNED-ROOM NIGHT, END TO END ───────────────────────────────────────

def test_an_owned_rooms_night_opens_measures_exits_and_closes_the_window(
        monkeypatch):
    """The room SPECTRA already holds. A start arrives, River's window
    opens and the fixtures answer, the one declared item is measured, the
    honest exit report is built, the window closes — and `pre_take`/
    `released` are never on the wire, because this seam never takes or
    releases a room it already owns."""
    _owner(lo.SPECTRA)
    measuring_session(monkeypatch)
    _fits(monkeypatch)
    _empty_devices(monkeypatch)
    _no_hold_to_close(monkeypatch)
    _one_item_measured(monkeypatch)
    river = _river(monkeypatch)
    night_run.save_declaration("lounge night", ITEMS)

    async def main():
        run = await night_run.start(EVENT)
        state_at_start = run.state
        await night_run._task
        return run, state_at_start

    run, state_at_start = _run(main())

    # THE RUN ITSELF.
    assert state_at_start == night_run.STATE_RUNNING
    assert run.state == night_run.STATE_COMPLETE
    assert run.refusal == ""
    assert run.take == {}, \
        "an owned room's night took the room — it already held it"

    # THE ONE ITEM WAS MEASURED.
    assert run.queue["declared"] == 1
    assert run.queue["counts"].get(capture_runs.STATUS_OK) == 1

    # THE EXIT REPORT.
    assert run.exit_report, "no exit report was built"
    assert "verified_at_the_light" in run.exit_report

    # THE WINDOW OPENED AND CLOSED.
    assert run.window.get("event") == pretake_ping.EVENT_WINDOW_OPEN
    assert run.window.get("ok") is True
    assert run.window.get("close", {}).get("event") == \
        pretake_ping.EVENT_WINDOW_CLOSE
    assert not night_window.holding(), \
        "the window marker survived the night — River is still held"

    # AND — THE WHOLE POINT — NEITHER pre_take NOR released EVER WENT OUT.
    assert river.events == [pretake_ping.EVENT_WINDOW_OPEN,
                            pretake_ping.EVENT_WINDOW_CLOSE], (
        f"an owned-room night sent something other than the window's own "
        f"two events: {river.events}")
    assert pretake_ping.EVENT_PRE_TAKE not in river.events
    assert pretake_ping.EVENT_RELEASED not in river.events


# ── A STALE DECLARATION NEVER OPENS THE WINDOW ─────────────────────────────

def test_a_stale_declaration_sends_no_window_open(monkeypatch):
    """`declaration_stale` is checked before anything else resolves, so a
    night that will not run must never have asked River for anything —
    not the mains, not a fixture wait, nothing."""
    _owner(lo.SPECTRA)
    river = _river(monkeypatch)
    night_run.save_declaration("old order", ITEMS)
    import json
    # A plain, unambiguous way past the window: the day after the Unix
    # epoch is stale under any `declared_at` math this module could
    # possibly compute against the present.
    with open(night_run._queue_path(), "r+", encoding="utf-8") as fh:
        body = json.load(fh)
        body["declared_at"] = 86400.0  # 1970-01-02 — hopelessly stale
        fh.seek(0), fh.truncate(), json.dump(body, fh)

    run = _run(night_run.start(EVENT))

    assert run.refusal == "declaration_stale"
    assert run.window == {}
    assert river.events == [], \
        f"a stale declaration still reached River: {river.events}"


# ── SPENT: NO SECOND RUN IN THE SAME WINDOW ────────────────────────────────

def test_a_spent_order_does_not_run_again_in_the_same_window(monkeypatch):
    _owner(lo.SPECTRA)
    measuring_session(monkeypatch)
    _fits(monkeypatch)
    _empty_devices(monkeypatch)
    _no_hold_to_close(monkeypatch)
    _one_item_measured(monkeypatch)
    night_run.save_declaration("lounge night", ITEMS)

    async def main():
        first = await night_run.start(EVENT)
        await night_run._task
        night_run.current = None
        second = await night_run.start(EVENT)
        return first, second

    first, second = _run(main())

    assert first.state == night_run.STATE_COMPLETE
    assert second.refusal == "declaration_spent"
    assert second.state == night_run.STATE_DECLINED
    assert "already had its try" in second.detail


# ── not_owned / no_instrument LEAVE IT UNSPENT ─────────────────────────────

def test_a_not_owned_decline_does_not_spend_the_declaration(monkeypatch):
    _owner(lo.RELEASED)
    night_run.save_declaration("lounge night", ITEMS)

    run = _run(night_run.start(EVENT))

    assert run.refusal == "not_owned"
    declaration = night_run.load_declaration()
    assert "spent_by" not in declaration
    assert night_run.declaration_window(declaration)["spent"] is False


def test_a_no_instrument_decline_does_not_spend_the_declaration(monkeypatch):
    _owner(lo.SPECTRA)
    # Deliberately no `measuring_session`: no camera at all.
    night_run.save_declaration("lounge night", ITEMS)

    run = _run(night_run.start(EVENT))

    assert run.refusal == "no_instrument"
    declaration = night_run.load_declaration()
    assert "spent_by" not in declaration
    assert night_run.declaration_window(declaration)["spent"] is False


def test_a_not_owned_decline_still_lets_the_same_window_try_again(
        monkeypatch):
    """The unspent half proven positively: a `not_owned` decline followed
    by taking ownership back lets the SAME declaration run later in the
    SAME window — it was never spent, so there is nothing to re-declare."""
    _owner(lo.RELEASED)
    night_run.save_declaration("lounge night", ITEMS)
    first = _run(night_run.start(EVENT))
    assert first.refusal == "not_owned"

    _owner(lo.SPECTRA)
    measuring_session(monkeypatch)
    _fits(monkeypatch)
    _empty_devices(monkeypatch)
    _no_hold_to_close(monkeypatch)
    _one_item_measured(monkeypatch)

    async def main():
        run = await night_run.start(EVENT)
        await night_run._task
        return run

    second = _run(main())
    assert second.state == night_run.STATE_COMPLETE, (
        "the same declaration could not run after an unspent not_owned "
        f"decline: {second.refusal} — {second.detail}")
