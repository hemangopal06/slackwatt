"""The targets for the first 100 live days, judged on hours worked out by hand."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

import polars as pl
import pytest

from slackwatt import trial

DAY = date(2026, 12, 23)


def hours(day: date, ba: str, errors: list[float], draw: list[float], **more: Any) -> pl.DataFrame:
    """Demand is 100 in every hour, inside a range of 90 to 110, under a limit of 150."""
    n = len(errors)
    return pl.DataFrame(
        {
            "target_day": [day.isoformat()] * n,
            "ba": [ba] * n,
            "demand": [100.0] * n,
            "q05": [90.0] * n,
            "q50": [100.0 + e for e in errors],
            "q95": [110.0] * n,
            "draw": draw,
            "load": [50.0] * n,
            "over_limit": [False] * n,
        }
    ).with_columns(**more)


def entry(day: date, issued: str) -> dict[str, Any]:
    """One grid whose day begins at 05:00 UTC and another an hour later."""
    begins = int((datetime(day.year, day.month, day.day) - datetime(1970, 1, 1)).total_seconds())
    regions = {"MISO": {"hours": [begins + 6 * 3600]}, "PJM": {"hours": [begins + 5 * 3600]}}
    return {"target_day": day.isoformat(), "issued_at": issued, "regions": regions}


def test_the_targets_are_the_ones_that_were_announced() -> None:
    """Changing one after its results began to arrive would make it worthless."""
    first, last = trial.START, trial.END
    assert first == date(2026, 12, 22)
    assert last == first + timedelta(99)
    assert trial.TARGETS == {
        "on_time": (95, 100),
        "cover90": (88, 92),
        "mape": (0, 3),
        "over": (0, 0.1),
        "energy": (0, 0.5),
    }


def test_measures_by_hand() -> None:
    day = pl.col("target_day").str.to_date()
    scored = pl.concat(
        [
            hours(DAY, "PJM", [1, -3], [50, 0]),  # 2% off, gives up half
            hours(DAY, "MISO", [4, 4], [50, 50], over_limit=pl.Series([True, False])),
            hours(DAY, "SRP", [30, 30], [50, 50], q95=pl.lit(95.0)),  # outside its range
            hours(DAY + timedelta(1), "PJM", [6, 6], [50, 50]),
        ]
    ).with_columns(day=day)
    got = trial.measure(scored)
    assert got["mape"] == pytest.approx((4 + 6) / 2)  # the median grid of each day, then the mean
    assert got["cover90"] == pytest.approx(100 * 6 / 8)
    assert got["over"] == pytest.approx(100 / 8)
    assert got["energy"] == pytest.approx(50 / 4)
    # A grid that was offered nothing has nothing to give up. The site must still build.
    none = hours(DAY, "SC", [1, 1], [0, 0], load=pl.lit(0.0)).with_columns(day=day)
    assert trial.measure(pl.concat([scored, none]))["energy"] == pytest.approx(50 / 4)


def test_only_forecasts_from_before_the_day_count() -> None:
    first, second = trial.START, trial.START + timedelta(1)
    book = [
        entry(first - timedelta(1), "2026-12-20T17:20:00Z"),  # before the 100 days
        entry(first, "2026-12-22T04:59:59Z"),
        entry(second, "2026-12-23T05:00:00Z"),  # PJM's day has begun
        entry(second + timedelta(1), "2026-12-23T17:20:00Z"),  # tomorrow's is not due yet
    ]
    p = trial.progress(book, hours(DAY, "PJM", [1], [50]).clear(), second)
    assert (p["due"], p["scored"]) == (2, 0)
    assert p["targets"]["on_time"] == {"low": 95, "high": 100, "now": 1, "ok": True}
    assert p["targets"]["mape"] == {"low": 0, "high": 3, "now": None, "ok": None}


@pytest.mark.parametrize(("missed", "ok"), [(5, True), (6, False)])
def test_five_days_may_be_missed(missed: int, ok: bool) -> None:
    today = trial.START + timedelta(missed - 1)
    p = trial.progress([], hours(DAY, "PJM", [1], [50]).clear(), today)
    assert p["targets"]["on_time"]["now"] == 0
    assert p["targets"]["on_time"]["ok"] is ok


def test_days_after_the_last_one_change_nothing() -> None:
    scored = pl.concat(
        [hours(trial.END, "PJM", [2], [50]), hours(trial.END + timedelta(1), "PJM", [40], [0])]
    )
    p = trial.progress([], scored, trial.END + timedelta(9))
    assert (p["due"], p["scored"]) == (100, 1)
    assert p["targets"]["mape"]["now"] == pytest.approx(2)
    assert p["targets"]["mape"]["ok"]
    assert p["targets"]["energy"]["now"] == 0


def test_past_winters_use_the_terms_of_their_own_year() -> None:
    days = [date(2023, 12, 21), date(2023, 12, 22), date(2024, 3, 31), date(2024, 4, 1)]
    forecasts = pl.DataFrame({"day": days, "ba": "PJM"}).with_columns(
        demand=pl.Series([100.0, 100.0, 130.0, 100.0]),
        q05=90.0,
        q50=100.0,
        q95=pl.lit(110.0),
    )
    terms = pl.DataFrame(
        {"ba": "PJM", "year": [2023, 2024], "margin": [1.0, 2.0], "load": [60.0, 40.0]}
    )
    got = trial.winters(forecasts, terms, {"PJM": (999.0, 150.0)})
    # December: 150 - 100 - 1 x 10 leaves 40 of 60. March: 150 - 100 - 2 x 10 leaves 30 of 40,
    # which is 10 more than there was room for.
    assert got.to_dicts() == [
        {
            "winter": 2024,
            "days": 2,
            "cover90": pytest.approx(50),
            "mape": pytest.approx(50 * 30 / 130),
            "over": pytest.approx(50),
            "energy": pytest.approx((100 / 3 + 25) / 2),
        }
    ]
