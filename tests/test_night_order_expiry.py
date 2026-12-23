"""THE NIGHT ORDER'S EXPIRY (HOUS-292-1) — a declared queue covers only the
FIRST sleep window after it was declared, and inside that window is spent
once a night runs on it or declines for any reason other than `not_owned`
or `no_instrument`.

THE RULE, STATED ONCE: a sleep window runs house-local noon on day D to
`PLANNED_END` (05:30 house time) on day D+1 — the same house clock
`night_run.planned_end_at` already anchors to. A declaration made at time
t covers the window that CONTAINS t, or, if t falls between 05:30 and
noon, the window starting that same noon.

THIS FILE IS THE WINDOW MATH AND THE GATE'S PLACEMENT — unit-level, no room
ever touched. The full gate-chain proof (a real `start()`/`would_start()`
call, both stale cases, the spend/no-spend cases, and the owned-room
end-to-end flow with River's window stubbed) is
`tests/test_night_order_expiry_e2e.py`'s job.

Nothing here touches his room: the ownership record and the night stores
are repointed exactly as `tests/test_night_run.py` repoints them, and
`tests/conftest.py`'s autouse `_isolated_night_run` does the rest.
"""
from __future__ import annotations

import asyncio
import json
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from conftest import measuring_session
from fx import light_ownership as lo
from spectra.services import mapping_refusals, night_run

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


def _local(y, mo, d, h, mi) -> float:
    tz = ZoneInfo(night_run.HOUSE_TZ)
    return datetime(y, mo, d, h, mi, tzinfo=tz).timestamp()


def _set_declared_at(ts: float, path=None) -> None:
    """Overwrite the stored declaration's `declared_at` ONLY — the raw
    dict, never re-serialized through `save_declaration` (which would stamp
    a fresh `declared_at` of its own and defeat the whole point of this
    helper)."""
    p = night_run._queue_path(path)
    with open(p, "r+", encoding="utf-8") as fh:
        body = json.load(fh)
        body["declared_at"] = ts
        fh.seek(0)
        fh.truncate()
        json.dump(body, fh)


def _fits(monkeypatch, *, total=30.0, window=9999.0):
    async def price(items, now=None):
        return {"items": [{"name": i.name, "seconds": total} for i in items],
                "total_seconds": total, "window_seconds": window,
                "planned_end": time.time() + window,
                "planned_end_label": night_run.PLANNED_END_LABEL}
    monkeypatch.setattr(night_run, "price_items", price)


# ── THE WINDOW MATH ─────────────────────────────────────────────────────────

def test_an_evening_declaration_covers_that_evening_through_next_mornings_end():
    """The order on file today ("Calibration One — first night", declared
    2026-09-02 21:36 EDT): an evening declaration covers noon THAT day
    through 05:30 the NEXT day."""
    declared_at = _local(2026, 9, 2, 21, 36)
    start, end = night_run._window_bounds(declared_at)
    assert start == pytest.approx(_local(2026, 9, 2, 12, 0))
    assert end == pytest.approx(_local(2026, 9, 3, 5, 30))


def test_a_small_hours_declaration_covers_the_window_already_open():
    """02:00 is still the small hours of the window that opened the
    PREVIOUS noon — a re-declaration at 2am must not be read as covering a
    window twelve hours in the future."""
    declared_at = _local(2026, 9, 3, 2, 0)
    start, end = night_run._window_bounds(declared_at)
    assert start == pytest.approx(_local(2026, 9, 2, 12, 0))
    assert end == pytest.approx(_local(2026, 9, 3, 5, 30))


@pytest.mark.parametrize("hour,minute", [(5, 30), (8, 0), (11, 59)])
def test_a_morning_gap_declaration_covers_the_window_starting_that_noon(
        hour, minute):
    """Between 05:30 and 12:00, a declaration covers the window that has
    not started yet — never the one that just ended."""
    declared_at = _local(2026, 9, 3, hour, minute)
    start, end = night_run._window_bounds(declared_at)
    assert start == pytest.approx(_local(2026, 9, 3, 12, 0))
    assert end == pytest.approx(_local(2026, 9, 4, 5, 30))


def test_declaration_window_reports_stale_once_the_end_has_passed():
    declaration = {"label": "old", "declared_at": _local(2026, 9, 2, 21, 36)}
    past_the_end = _local(2026, 9, 3, 6, 0)
    before_the_end = _local(2026, 9, 3, 5, 0)
    assert night_run.declaration_window(
        declaration, now=past_the_end)["stale"] is True
    assert night_run.declaration_window(
        declaration, now=before_the_end)["stale"] is False


def test_declaration_window_with_no_declared_at_is_never_stale_or_spent():
    """A hand-edited or legacy declaration missing `declared_at` entirely —
    there is no window to have passed, so this reads as neither stale nor
    spent rather than guessing either way."""
    out = night_run.declaration_window({"label": "x"})
    assert out["stale"] is False
    assert out["spent"] is False


def test_declaration_window_reports_the_spent_marker_untouched():
    declaration = {"label": "x", "declared_at": time.time(),
                   "spent_by": {"run_id": "abc123", "reason": "will_not_fit"}}
    out = night_run.declaration_window(declaration)
    assert out["spent"] is True
    assert out["spent_by"] == {"run_id": "abc123", "reason": "will_not_fit"}


# ── THE GATE: STALE, BEFORE THE INSTRUMENT CHECK ───────────────────────────

def test_a_stale_declaration_declines_even_with_no_camera(monkeypatch):
    """House's own ask: staleness is checked BEFORE the instrument gate, so
    today's order (2026-09-02, no camera) answers `declaration_stale` and
    not `no_instrument` — the camera being absent is not why this declines."""
    _owner(lo.SPECTRA)
    night_run.save_declaration("Calibration One - first night", ITEMS)
    _set_declared_at(_local(2026, 9, 2, 21, 36))
    # Deliberately NOT calling measuring_session: no camera is configured,
    # and the point is that this never gets asked.
    run = _run(night_run.start(EVENT))
    assert run.refusal == "declaration_stale"
    assert "stale" in run.detail
    assert "Calibration One - first night" in run.detail


def test_would_start_and_start_agree_on_a_stale_declaration(monkeypatch):
    _owner(lo.SPECTRA)
    night_run.save_declaration("nightly", ITEMS)
    _set_declared_at(_local(2020, 1, 1, 21, 0))
    preflight = _run(night_run.would_start())
    run = _run(night_run.start(EVENT))
    assert preflight["would_start"] is False
    assert preflight["code"] == "declaration_stale" == run.refusal
    assert preflight["reason"] == run.detail


def test_a_fresh_declaration_is_not_stale(monkeypatch):
    """`save_declaration` stamps `declared_at` at call time — a declaration
    just made is for the window that just opened (or is about to), never
    stale."""
    _owner(lo.SPECTRA)
    measuring_session(monkeypatch)
    _fits(monkeypatch)
    night_run.save_declaration("nightly", ITEMS)
    declaration = night_run.load_declaration()
    window = night_run.declaration_window(declaration)
    assert window["stale"] is False
    assert window["spent"] is False


def test_redeclaring_a_stale_order_clears_the_staleness():
    """Re-declaring is the deliberate way to run another night — a fresh
    declaration is never stale, whatever the one it replaced was."""
    _owner(lo.SPECTRA)
    night_run.save_declaration("old", ITEMS)
    _set_declared_at(_local(2020, 1, 1, 21, 0))
    assert night_run.declaration_window(
        night_run.load_declaration())["stale"] is True

    night_run.save_declaration("fresh", ITEMS)
    window = night_run.declaration_window(night_run.load_declaration())
    assert window["stale"] is False
    assert window["spent"] is False


# ── THE GATE: SPENT ─────────────────────────────────────────────────────────

def test_a_spent_declaration_declines_in_the_same_window(monkeypatch):
    _owner(lo.SPECTRA)
    measuring_session(monkeypatch)
    _fits(monkeypatch)
    night_run.save_declaration("nightly", ITEMS)
    night_run._mark_spent("abc123def456", "will_not_fit")

    run = _run(night_run.start(EVENT))
    assert run.refusal == "declaration_spent"
    assert "already had its try" in run.detail


def test_would_start_and_start_agree_on_a_spent_declaration(monkeypatch):
    _owner(lo.SPECTRA)
    measuring_session(monkeypatch)
    _fits(monkeypatch)
    night_run.save_declaration("nightly", ITEMS)
    night_run._mark_spent("abc123def456", "will_not_fit")

    preflight = _run(night_run.would_start())
    run = _run(night_run.start(EVENT))
    assert preflight["would_start"] is False
    assert preflight["code"] == "declaration_spent" == run.refusal
    assert preflight["reason"] == run.detail


def test_mark_spent_mutates_only_its_own_field(monkeypatch):
    """The raw-dict write: every other field the declaration carried
    survives a spend untouched, including one `save_declaration` itself
    does not know about."""
    _owner(lo.SPECTRA)
    night_run.save_declaration("nightly", ITEMS)
    before = dict(night_run.load_declaration())
    before["hand_added"] = "untouched"
    with open(night_run._queue_path(), "w", encoding="utf-8") as fh:
        json.dump(before, fh)

    night_run._mark_spent("abc123def456", "will_not_fit")

    after = night_run.load_declaration()
    assert after["hand_added"] == "untouched"
    assert after["label"] == "nightly"
    assert after["declared_at"] == before["declared_at"]
    assert after["spent_by"] == {"run_id": "abc123def456",
                                 "reason": "will_not_fit"}


# ── THE ORDER OF OPERATIONS: GATE PLACEMENT, PROVEN BEHAVIORALLY ───────────

def test_a_patched_stale_answer_overrides_an_actually_fresh_declaration(
        monkeypatch):
    """`start()` and `would_start()` must not grow a private copy of the
    staleness/spend gate — patch `declaration_window` (the one shared
    function, exactly as `_fits` above patches `price_items`) on a
    declaration that is genuinely fresh, and both paths still decline as
    stale: the only thing either one consults is this function's own
    answer, never a private re-derivation that would have gotten this one
    right."""
    _owner(lo.SPECTRA)
    night_run.save_declaration("nightly", ITEMS)

    def fake_window(declaration, *, now=None):
        return {"stale": True, "spent": False, "window_start": time.time(),
                "window_end": time.time(), "spent_by": {}}

    monkeypatch.setattr(night_run, "declaration_window", fake_window)
    preflight = _run(night_run.would_start())
    run = _run(night_run.start(EVENT))
    assert preflight["would_start"] is False
    assert preflight["code"] == "declaration_stale" == run.refusal


def test_a_patched_spent_answer_overrides_an_actually_unspent_declaration(
        monkeypatch):
    """Same proof, for `spent`: a declaration never marked spent still
    declines as spent once the shared function says so."""
    _owner(lo.SPECTRA)
    night_run.save_declaration("nightly", ITEMS)

    def fake_window(declaration, *, now=None):
        return {"stale": False, "spent": True, "window_start": time.time(),
                "window_end": time.time(),
                "spent_by": {"run_id": "abc123", "reason": "will_not_fit"}}

    monkeypatch.setattr(night_run, "declaration_window", fake_window)
    preflight = _run(night_run.would_start())
    run = _run(night_run.start(EVENT))
    assert preflight["would_start"] is False
    assert preflight["code"] == "declaration_spent" == run.refusal


def test_a_patched_fresh_answer_overrides_an_actually_stale_declaration(
        monkeypatch):
    """The other direction: a declaration that IS genuinely stale by its
    own real `declared_at` still runs PAST the stale/spent gate once the
    shared function is patched to say it is fine — proving the gate's
    yes/no is entirely `declaration_window`'s to give, never something
    `start`/`would_start` would get right on their own. With no camera
    configured, the next real gate (the instrument check) is what actually
    declines it here, never `declaration_stale`."""
    _owner(lo.SPECTRA)
    night_run.save_declaration("nightly", ITEMS)
    _set_declared_at(_local(2020, 1, 1, 21, 0))
    assert night_run.declaration_window(
        night_run.load_declaration())["stale"] is True

    def fake_window(declaration, *, now=None):
        return {"stale": False, "spent": False, "window_start": time.time(),
                "window_end": time.time(), "spent_by": {}}

    monkeypatch.setattr(night_run, "declaration_window", fake_window)
    preflight = _run(night_run.would_start())
    run = _run(night_run.start(EVENT))
    assert preflight["code"] not in ("declaration_stale", "declaration_spent")
    assert run.refusal not in ("declaration_stale", "declaration_spent")
    assert preflight["code"] == "no_instrument" == run.refusal


# ── mapping_refusals' OWN SENTENCES ─────────────────────────────────────────

def test_the_stale_sentence_names_the_label_and_when_the_window_ended():
    sentence = mapping_refusals.night_declaration_stale(
        "Calibration One - first night", "2026-09-03 05:30 house time")
    assert "Calibration One - first night" in sentence
    assert "2026-09-03 05:30 house time" in sentence
    assert "stale" in sentence
    assert "Nothing was measured" in sentence


def test_the_spent_sentence_names_the_label():
    sentence = mapping_refusals.night_declaration_spent("nightly")
    assert "nightly" in sentence
    assert "already had its try" in sentence
    assert "Nothing was measured" in sentence


# ── THE WIRE: GET /night-run/queue SHOWS THE WINDOW ─────────────────────────

def _client():
    from fastapi.testclient import TestClient
    from spectra.app import create_app
    return TestClient(create_app())


def test_get_queue_reports_a_stale_declaration():
    _owner(lo.SPECTRA)
    night_run.save_declaration("old", ITEMS)
    _set_declared_at(_local(2020, 1, 1, 21, 0))
    with _client() as client:
        resp = client.get("/api/night-run/queue")
    assert resp.status_code == 200
    body = resp.json()
    assert body["declared"] is True
    assert body["window"]["stale"] is True
    assert body["window"]["spent"] is False


def test_get_queue_reports_no_window_with_nothing_declared():
    with _client() as client:
        resp = client.get("/api/night-run/queue")
    assert resp.status_code == 200
    body = resp.json()
    assert body["declared"] is False
    assert body["window"] is None
