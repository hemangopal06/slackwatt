"""US holidays that visibly change electricity demand."""

from __future__ import annotations

from datetime import date, timedelta
from functools import cache


def _nth(year: int, month: int, weekday: int, n: int) -> date:
    """n-th weekday of a month (Monday = 0); n = -1 means the last one."""
    if n > 0:
        first = date(year, month, 1)
        return first + timedelta((weekday - first.weekday()) % 7 + 7 * (n - 1))
    last = date(year + month // 12, month % 12 + 1, 1) - timedelta(1)
    return last - timedelta((last.weekday() - weekday) % 7)


@cache
def holidays(year: int) -> dict[date, int]:
    """Holiday dates mapped to a stable id (1..11)."""
    thanksgiving = _nth(year, 11, 3, 4)
    days = [
        date(year, 1, 1),
        _nth(year, 1, 0, 3),
        _nth(year, 2, 0, 3),
        _nth(year, 5, 0, -1),
        date(year, 7, 4),
        _nth(year, 9, 0, 1),
        thanksgiving,
        thanksgiving + timedelta(1),
        date(year, 12, 24),
        date(year, 12, 25),
        date(year, 12, 31),
    ]
    return {d: i for i, d in enumerate(days, start=1)}


def holiday_id(day: date) -> int:
    """0 on ordinary days, otherwise the holiday's id."""
    return holidays(day.year).get(day, 0)
