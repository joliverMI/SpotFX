"""THE SEASON DATE CLOCK — which season today falls in (phase 4 of
/home/javi/fleet-spotfx/data/seasons-mode-design/report.md).

PURE FUNCTIONS, NO I/O. Nothing here reads a store, a clock daemon or Home
Assistant; `today` is always passed in. That is what makes the whole date
language testable without a room — tests/test_seasons_window.py drives it
against real calendar dates.

HOUSE TIME, not UTC and not the process's locale — a systemd unit's TZ is
not a fact about his house. Same zone spectra/services/night_run.py:161 and
spectra/services/sonic_usage.py anchor to, for the same reason.

═══ THE THREE ANCHORS ═══

Every season he named is expressible with three kinds, and needs all three:

  fixed        a month and a day — "1 Oct", "6 Jan"
  nth_weekday  "the 4th Thursday of November" — Thanksgiving moves every
               year, so "the day after Thanksgiving" cannot be a date
  easter       the Gregorian computus — 28 Mar in 2027, 16 Apr in 2028

plus `offset_days` on any of them, which is what expresses "the day AFTER
Thanksgiving" (+1) and "the week before Easter" (-7).

═══ THE WRAP ═══

Christmas runs from the day after Thanksgiving to 6 January, so its end
falls in the NEXT calendar year. `active_on` needs no special case for
December: it tries this year's window and last year's, and a window whose
end resolves before its start simply has its end taken from the following
year. One rule, both halves of the wrap.

═══ WHEN TWO SEASONS CLAIM ONE DAY ═══

They genuinely do. Christmas (41 days) and New Year's Eve (3 days) overlap
on 30 Dec, 31 Dec and 1 Jan, and across a whole year that is the only clash
among the nine seeded seasons. `pick` resolves it:

  the higher `priority` wins; among equal priorities THE NARROWER WINDOW
  WINS; a remaining tie goes to the name.

Every seeded season has `priority: 0`, so in practice narrower-wins decides,
and it gives New Year's Eve those three days with nothing authored — the
answer a person would expect. `priority` is the override for when it is not:
authoring one non-zero value settles the matter whatever the widths are,
which is the only way a WIDE season can be made to beat a narrow one.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Iterable, Optional
from zoneinfo import ZoneInfo

from spectra.models.season import DateAnchor, Season, SeasonWindow

#: HOUSE TIME (see this module's docstring).
HOUSE_TZ = "America/New_York"


def today_house(now: Optional[datetime] = None) -> date:
    """Today's date in HOUSE time. `now` is for tests."""
    tz = ZoneInfo(HOUSE_TZ)
    return (now.astimezone(tz) if now is not None else datetime.now(tz)).date()


def nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    """The n-th `weekday` (Mon=0 … Sun=6) of `month`. n < 0 counts back
    from the end of the month, so -1 is the last one."""
    if n > 0:
        d = date(year, month, 1)
        d += timedelta(days=(weekday - d.weekday()) % 7)
        return d + timedelta(weeks=n - 1)
    nxt = date(year + (month == 12), (month % 12) + 1, 1)
    d = nxt - timedelta(days=1)
    d -= timedelta(days=(d.weekday() - weekday) % 7)
    return d - timedelta(weeks=(-n) - 1)


def easter(year: int) -> date:
    """Easter Sunday, anonymous Gregorian computus. Verified against
    2026-04-05, 2027-03-28 and 2028-04-16 in tests/test_seasons_window.py."""
    a, b, c = year % 19, year // 100, year % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    ell = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * ell) // 451
    month = (h + ell - 7 * m + 114) // 31
    day = ((h + ell - 7 * m + 114) % 31) + 1
    return date(year, month, day)


def resolve(anchor: DateAnchor, year: int) -> date:
    """One anchor as a concrete date in `year`.

    Raises ValueError for a month/day pair that year has no room for (29
    Feb in a common year). The model already refuses a kind missing its
    own parts, so this is the only remaining failure and callers treat it
    as "this window does not apply to that year"."""
    if anchor.kind == "easter":
        base = easter(year)
    elif anchor.kind == "nth_weekday":
        base = nth_weekday(year, int(anchor.month), int(anchor.weekday),
                           int(anchor.n))
    else:
        base = date(year, int(anchor.month), int(anchor.day))
    return base + timedelta(days=anchor.offset_days)


def resolve_window(window: SeasonWindow, year: int) -> Optional[tuple[date, date]]:
    """(start, end) for the window anchored in `year`, with the end taken
    from the following year when it would otherwise fall before the start
    — THE WRAP. None when the window cannot be resolved for that year."""
    try:
        start = resolve(window.start, year)
        end = resolve(window.end, year)
        if end < start:
            end = resolve(window.end, year + 1)
    except ValueError:
        return None
    return (start, end) if end >= start else None


def window_for(window: SeasonWindow, day: date) -> Optional[tuple[date, date]]:
    """The resolved window CONTAINING `day`, or None. Tries this year's
    anchoring and last year's, which is what carries a wrapped window
    across New Year with no December special case."""
    for year in (day.year, day.year - 1):
        span = resolve_window(window, year)
        if span is not None and span[0] <= day <= span[1]:
            return span
    return None


def active_window(season: Season, day: date) -> Optional[tuple[date, date]]:
    """The season's window containing `day`, or None. A season with
    `auto: false` or no windows is never automatic and answers None —
    Hanukkah (lunisolar, not computable) and Winter (Home Assistant turns
    it on from the weather) are both that shape."""
    if not season.is_automatic:
        return None
    for window in season.windows:
        span = window_for(window, day)
        if span is not None:
            return span
    return None


def width_days(span: tuple[date, date]) -> int:
    return (span[1] - span[0]).days + 1


def pick(seasons: Iterable[Season], day: date) -> Optional[tuple[Season, tuple[date, date]]]:
    """The season the clock selects for `day`, with its resolved window, or
    None.

    The higher `priority` wins, then THE NARROWER WINDOW, then the name
    (this module's docstring) — so the answer is total and stable rather
    than depending on the order the library happens to be stored in. With
    every season at the default `priority: 0`, which is how they are
    seeded, this is simply narrower-wins."""
    hits: list[tuple[Season, tuple[date, date]]] = []
    for season in seasons:
        span = active_window(season, day)
        if span is not None:
            hits.append((season, span))
    if not hits:
        return None
    hits.sort(key=lambda h: (-h[0].priority, width_days(h[1]), h[0].name.lower()))
    return hits[0]


#: `next_change` is the one expensive thing here — measured 1.34 ms against
#: 0.29 ms for a single `pick` over his ten seasons — and `seasons.status()`
#: calls it on every engine-status read while its answer changes once a DAY.
#: So it is memoised on (the day, the seasons' own identity): a different day
#: or any edit to a season recomputes it, and nothing else does. Bounded at
#: one entry, because only today's answer is ever asked for.
_next_change_memo: dict = {}


def reset_memo() -> None:
    """Tests: forget the memoised answer so a prior test's pool/day cannot
    leak into the next one."""
    _next_change_memo.clear()


def _pool_key(pool: list[Season]) -> tuple:
    """Cheap identity of a season pool for the memo: anything that could
    change the clock's answer moves `updated_ms`, because every write goes
    through seasons_store.put_season."""
    return tuple((s.id, s.updated_ms) for s in pool)


def next_change(seasons: Iterable[Season], day: date,
                horizon_days: int = 400) -> Optional[tuple[date, Optional[str]]]:
    """(date, the season's name or None) of the next day the clock's answer
    DIFFERS from today's, searched forward a day at a time.

    A day at a time rather than by candidate boundary on purpose: the
    narrower-wins rule means the answer can change on a day that is nobody's
    boundary (Christmas resumes on 2 Jan, the day after New Year's Eve ends).
    Memoised per day — see `_next_change_memo` — so the 400 iterations run
    once a day rather than on every status read. None when it does not
    change inside the horizon."""
    pool = list(seasons)
    key = (day, horizon_days, _pool_key(pool))
    if key in _next_change_memo:
        return _next_change_memo[key]
    out = _next_change_uncached(pool, day, horizon_days)
    _next_change_memo.clear()
    _next_change_memo[key] = out
    return out


def _next_change_uncached(pool: list[Season], day: date,
                          horizon_days: int) -> Optional[tuple[date, Optional[str]]]:
    now = pick(pool, day)
    now_id = now[0].id if now is not None else None
    for step in range(1, horizon_days + 1):
        d = day + timedelta(days=step)
        nxt = pick(pool, d)
        nxt_id = nxt[0].id if nxt is not None else None
        if nxt_id != now_id:
            return d, (nxt[0].name if nxt is not None else None)
    return None


def window_words(window: SeasonWindow, day: Optional[date] = None) -> str:
    """The window as a person would say it, with the dates it resolves to
    for `day`'s year when they can be worked out — the one place this
    sentence is spelled, so the page, Sonic and the status agree."""
    words = f"{window.start.words()} → {window.end.words()}"
    if day is None:
        return words
    span = window_for(window, day) or resolve_window(window, day.year)
    if span is None:
        return words
    fmt = "%-d %b"
    try:
        dates = f"{span[0].strftime(fmt)} → {span[1].strftime(fmt)}"
    except ValueError:                                   # pragma: no cover
        return words
    return dates if dates != words else words
