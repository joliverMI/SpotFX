"""HOUSE SEASONS' date clock (spectra/services/season_clock.py).

Pure functions, so these proofs need no room, no store and no clock:

  1. The three anchors resolve to the dates a calendar gives — Thanksgiving
     for three years, Easter for three years, a plain month/day, and the
     offsets that express "the day AFTER Thanksgiving" and "the week before
     Easter".
  2. A window whose end falls before its start WRAPS New Year, and does so
     on both sides of 1 January with no special case for December.
  3. When two seasons claim one day the NARROWER window wins, `priority`
     overrides that, and the answer is total and order-independent.
  4. A season with no windows, or with `auto: false`, is never selected by
     the clock — Hanukkah and Winter are both that shape.
  5. `next_change` finds the next day the answer differs, including a day
     that is nobody's own boundary.
"""
from __future__ import annotations

from datetime import date

import pytest

from spectra.models.season import DateAnchor, Season, SeasonWindow
from spectra.services import season_clock as sc

THANKSGIVING = {"kind": "nth_weekday", "month": 11, "weekday": 3, "n": 4}


def _season(name, start=None, end=None, *, auto=True, priority=0, windows=None):
    if windows is None:
        windows = ([SeasonWindow(start=DateAnchor(**start), end=DateAnchor(**end))]
                   if start is not None else [])
    return Season(name=name, auto=auto, priority=priority, windows=windows)


# ═══ 1. the three anchors ═══════════════════════════════════════════════════

@pytest.mark.parametrize("year,expected", [
    (2025, date(2025, 11, 27)),
    (2026, date(2026, 11, 26)),
    (2027, date(2027, 11, 25)),
    (2028, date(2028, 11, 23)),
])
def test_thanksgiving_is_the_fourth_thursday_of_november(year, expected):
    assert sc.nth_weekday(year, 11, 3, 4) == expected


def test_a_negative_n_counts_back_from_the_end_of_the_month():
    # The last Monday of May 2027 is the 31st; the last Sunday is the 30th.
    assert sc.nth_weekday(2027, 5, 0, -1) == date(2027, 5, 31)
    assert sc.nth_weekday(2027, 5, 6, -1) == date(2027, 5, 30)
    assert sc.nth_weekday(2027, 5, 0, -2) == date(2027, 5, 24)


@pytest.mark.parametrize("year,expected", [
    (2026, date(2026, 4, 5)),
    (2027, date(2027, 3, 28)),
    (2028, date(2028, 4, 16)),
])
def test_easter_matches_the_computus(year, expected):
    assert sc.easter(year) == expected


def test_an_offset_is_what_expresses_the_day_after_thanksgiving():
    anchor = DateAnchor(**THANKSGIVING, offset_days=1)
    assert sc.resolve(anchor, 2026) == date(2026, 11, 27)
    assert sc.resolve(anchor, 2027) == date(2027, 11, 26)


def test_an_offset_also_expresses_the_week_before_easter():
    assert sc.resolve(DateAnchor(kind="easter", offset_days=-7), 2027) \
        == date(2027, 3, 21)
    assert sc.resolve(DateAnchor(kind="easter", offset_days=1), 2027) \
        == date(2027, 3, 29)


def test_a_fixed_anchor_is_a_month_and_a_day():
    assert sc.resolve(DateAnchor(kind="fixed", month=10, day=1), 2027) \
        == date(2027, 10, 1)


def test_a_date_that_year_has_no_room_for_does_not_raise_out_of_the_window():
    """29 Feb in a common year: resolve_window answers None rather than
    letting a ValueError escape into the tick."""
    leap_day = SeasonWindow(start=DateAnchor(kind="fixed", month=2, day=29),
                            end=DateAnchor(kind="fixed", month=3, day=2))
    assert sc.resolve_window(leap_day, 2027) is None
    assert sc.resolve_window(leap_day, 2028) == (date(2028, 2, 29), date(2028, 3, 2))


def test_the_model_refuses_an_anchor_missing_its_own_parts():
    with pytest.raises(ValueError):
        DateAnchor(kind="fixed", month=10)
    with pytest.raises(ValueError):
        DateAnchor(kind="nth_weekday", month=11, weekday=3)     # no n
    with pytest.raises(ValueError):
        DateAnchor(kind="nth_weekday", month=11, weekday=3, n=0)
    # easter needs nothing of its own
    assert DateAnchor(kind="easter").kind == "easter"


# ═══ 2. the wrap ═══════════════════════════════════════════════════════════

CHRISTMAS = SeasonWindow(start=DateAnchor(**THANKSGIVING, offset_days=1),
                         end=DateAnchor(kind="fixed", month=1, day=6))


@pytest.mark.parametrize("day,inside", [
    (date(2026, 11, 25), False),      # the day before Thanksgiving 2026
    (date(2026, 11, 26), False),      # Thanksgiving itself
    (date(2026, 11, 27), True),       # the day after — it opens
    (date(2026, 12, 25), True),
    (date(2026, 12, 31), True),
    (date(2027, 1, 1), True),         # the far side of New Year
    (date(2027, 1, 6), True),         # the last day
    (date(2027, 1, 7), False),
    (date(2027, 6, 1), False),
    (date(2027, 11, 25), False),      # Thanksgiving 2027
    (date(2027, 11, 26), True),       # and it opens again, recomputed
])
def test_a_wrapped_window_carries_across_new_year(day, inside):
    assert (sc.window_for(CHRISTMAS, day) is not None) is inside


def test_the_wrapped_window_reports_the_same_span_from_either_side():
    before = sc.window_for(CHRISTMAS, date(2026, 12, 20))
    after = sc.window_for(CHRISTMAS, date(2027, 1, 3))
    assert before == after == (date(2026, 11, 27), date(2027, 1, 6))
    assert sc.width_days(before) == 41


# ═══ 3. two seasons, one day ═══════════════════════════════════════════════

def _xmas():
    return _season("Christmas", windows=[CHRISTMAS])


def _nye():
    return _season("New Year's Eve", {"kind": "fixed", "month": 12, "day": 30},
                   {"kind": "fixed", "month": 1, "day": 1})


def test_the_narrower_window_wins_the_days_they_share():
    pool = [_xmas(), _nye()]
    for day in (date(2026, 12, 30), date(2026, 12, 31), date(2027, 1, 1)):
        hit = sc.pick(pool, day)
        assert hit is not None and hit[0].name == "New Year's Eve", day
    # and Christmas has the days on either side of that
    for day in (date(2026, 12, 29), date(2027, 1, 2)):
        hit = sc.pick(pool, day)
        assert hit is not None and hit[0].name == "Christmas", day


def test_the_answer_does_not_depend_on_the_order_the_library_stores_them():
    a, b = _xmas(), _nye()
    day = date(2026, 12, 31)
    assert sc.pick([a, b], day)[0].name == sc.pick([b, a], day)[0].name


def test_priority_overrides_the_narrower_window():
    xmas = _season("Christmas", windows=[CHRISTMAS], priority=5)
    hit = sc.pick([xmas, _nye()], date(2026, 12, 31))
    assert hit is not None and hit[0].name == "Christmas"


def test_priority_wins_over_width_in_either_direction():
    """A low priority also loses a day it would otherwise win on width."""
    nye = _season("New Year's Eve", {"kind": "fixed", "month": 12, "day": 30},
                  {"kind": "fixed", "month": 1, "day": 1}, priority=-1)
    hit = sc.pick([_xmas(), nye], date(2026, 12, 31))
    assert hit is not None and hit[0].name == "Christmas"


def test_priority_settles_two_windows_of_the_same_width():
    a = _season("A", {"kind": "fixed", "month": 3, "day": 1},
                {"kind": "fixed", "month": 3, "day": 5})
    b = _season("B", {"kind": "fixed", "month": 3, "day": 1},
                {"kind": "fixed", "month": 3, "day": 5}, priority=1)
    hit = sc.pick([a, b], date(2027, 3, 3))
    assert hit is not None and hit[0].name == "B"


def test_only_christmas_and_new_years_eve_clash_across_a_whole_year():
    """The nine seeded windows, swept day by day. One clash, three days."""
    from datetime import timedelta
    pool = [
        _xmas(), _nye(),
        _season("Valentine's", {"kind": "fixed", "month": 2, "day": 7},
                {"kind": "fixed", "month": 2, "day": 15}),
        _season("St. Patrick's", {"kind": "fixed", "month": 3, "day": 14},
                {"kind": "fixed", "month": 3, "day": 18}),
        _season("Easter", {"kind": "easter", "offset_days": -7},
                {"kind": "easter", "offset_days": 1}),
        _season("Independence Day", {"kind": "fixed", "month": 6, "day": 28},
                {"kind": "fixed", "month": 7, "day": 5}),
        _season("Halloween", {"kind": "fixed", "month": 10, "day": 1},
                {"kind": "fixed", "month": 10, "day": 31}),
        _season("Thanksgiving", {**THANKSGIVING, "offset_days": -6}, THANKSGIVING),
        # Winter and Hanukkah carry no windows at all
        _season("Winter", auto=False), _season("Hanukkah", auto=False),
    ]
    clashes: dict = {}
    day = date(2027, 1, 1)
    while day <= date(2027, 12, 31):
        hits = [s.name for s in pool if sc.active_window(s, day) is not None]
        if len(hits) > 1:
            clashes.setdefault(tuple(sorted(hits)), []).append(day)
        day += timedelta(days=1)
    assert list(clashes) == [("Christmas", "New Year's Eve")]
    assert len(next(iter(clashes.values()))) == 3


# ═══ 4. a season the clock never selects ═══════════════════════════════════

def test_a_season_with_no_windows_is_never_selected():
    """Winter and Hanukkah: Home Assistant and a person drive them (the
    Admiral, 2026-12-01, on Winter: "use home assistant")."""
    winter = _season("Winter", auto=False)
    assert winter.is_automatic is False
    for day in (date(2027, 1, 20), date(2027, 7, 4)):
        assert sc.active_window(winter, day) is None
        assert sc.pick([winter], day) is None


def test_auto_false_is_honoured_even_with_a_window_authored():
    dated_but_off = _season("Halloween", {"kind": "fixed", "month": 10, "day": 1},
                            {"kind": "fixed", "month": 10, "day": 31}, auto=False)
    assert sc.active_window(dated_but_off, date(2027, 10, 15)) is None


def test_an_empty_pool_answers_none():
    assert sc.pick([], date(2027, 5, 1)) is None
    assert sc.next_change([], date(2027, 5, 1)) is None


# ═══ 5. the next change ════════════════════════════════════════════════════

def test_next_change_finds_the_day_the_answer_differs():
    pool = [_season("Halloween", {"kind": "fixed", "month": 10, "day": 1},
                    {"kind": "fixed", "month": 10, "day": 31})]
    assert sc.next_change(pool, date(2027, 9, 28)) == (date(2027, 10, 1), "Halloween")
    assert sc.next_change(pool, date(2027, 10, 5)) == (date(2027, 11, 1), None)


def test_next_change_sees_a_day_that_is_nobody_s_own_boundary():
    """2 Jan is neither window's edge: New Year's Eve ended on the 1st and
    Christmas resumes because the narrower window stopped winning."""
    pool = [_xmas(), _nye()]
    assert sc.next_change(pool, date(2026, 12, 31)) == (date(2027, 1, 2), "Christmas")


def test_next_change_is_memoised_per_day_and_per_edit():
    """It is the one expensive call here (measured 1.34 ms against 0.29 ms
    for a single pick) and seasons.status() makes it on every engine-status
    read, so it is cached — but an EDIT to a season must still recompute,
    or the clock would report yesterday's answer forever."""
    halloween = _season("Halloween", {"kind": "fixed", "month": 10, "day": 1},
                        {"kind": "fixed", "month": 10, "day": 31})
    day = date(2027, 9, 1)
    assert sc.next_change([halloween], day) == (date(2027, 10, 1), "Halloween")
    # the same question twice is the same answer, from the memo
    assert sc.next_change([halloween], day) == (date(2027, 10, 1), "Halloween")

    # a WIDENED window is a different answer, and the memo must not hide it
    wider = halloween.model_copy(update={
        "windows": [SeasonWindow(start=DateAnchor(kind="fixed", month=9, day=20),
                                 end=DateAnchor(kind="fixed", month=10, day=31))],
        "updated_ms": halloween.updated_ms + 1})
    assert sc.next_change([wider], day) == (date(2027, 9, 20), "Halloween")

    # and a different day is its own answer
    assert sc.next_change([halloween], date(2027, 10, 5)) == (date(2027, 11, 1), None)


def test_next_change_gives_up_past_its_horizon_rather_than_looping():
    pool = [_season("Halloween", {"kind": "fixed", "month": 10, "day": 1},
                    {"kind": "fixed", "month": 10, "day": 31})]
    assert sc.next_change(pool, date(2027, 11, 5), horizon_days=30) is None


# ═══ words ═════════════════════════════════════════════════════════════════

def test_an_anchor_says_itself_the_way_a_person_would():
    assert DateAnchor(kind="fixed", month=10, day=1).words() == "1 Oct"
    assert DateAnchor(**THANKSGIVING, offset_days=1).words() == \
        "the 4th Thursday of November + 1 day"
    assert DateAnchor(kind="easter", offset_days=-7).words() == "Easter - 7 days"
    assert DateAnchor(kind="nth_weekday", month=5, weekday=0, n=-1).words() == \
        "the 1st Monday from the end of May"


def test_a_window_says_its_resolved_dates_when_a_day_is_given():
    assert sc.window_words(CHRISTMAS, date(2026, 12, 1)) == "27 Nov → 6 Jan"
    assert sc.window_words(CHRISTMAS) == \
        "the 4th Thursday of November + 1 day → 6 Jan"


def test_house_time_is_the_zone_the_rest_of_the_house_anchors_to():
    from datetime import datetime, timezone
    assert sc.HOUSE_TZ == "America/New_York"
    # 03:30 UTC on 2 Dec is still 1 Dec in his house.
    night = datetime(2026, 12, 2, 3, 30, tzinfo=timezone.utc)
    assert sc.today_house(night) == date(2026, 12, 1)
