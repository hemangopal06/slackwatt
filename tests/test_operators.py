"""An unfair opponent would make our own forecast look better than it is."""

from __future__ import annotations

from datetime import date, datetime, timedelta

import numpy as np
import polars as pl
import pytest

from slackwatt.features import with_local_time
from slackwatt.operators import line_up, unbias

START = datetime(2024, 9, 25, 4)  # midnight in New York


def filings(code: str = "PJM", days: int = 60) -> pl.DataFrame:
    """Demand with a daily shape, and an operator that is off by a different share each hour."""
    valid = [START + timedelta(hours=i) for i in range(24 * days)]
    rng = np.random.default_rng(2)
    df = pl.DataFrame({"ba": code, "valid": valid}).with_columns(
        pl.Series("demand", 1000 + 200 * np.sin(np.arange(len(valid)) / 24 * 2 * np.pi))
        * pl.Series(rng.normal(1, 0.02, len(valid)))
    )
    return with_local_time(df).with_columns(
        (pl.col("demand") * (1 - 0.01 * pl.col("hour"))).alias("operator_forecast")
    )


def test_only_early_filers_are_moved() -> None:
    df = pl.concat([filings("PJM", 3), filings("MISO", 3)]).filter(
        pl.col("valid") != START + timedelta(hours=30)  # a gap must not pull later hours forward
    )
    moved = line_up(df)
    assert moved.drop("operator_forecast").equals(df.drop("operator_forecast"))
    old, new = (x.filter(ba="MISO")["operator_forecast"] for x in (df, moved))
    assert new.equals(old)
    was = dict(df.filter(ba="PJM").select("valid", "operator_forecast").iter_rows())
    for valid, value in moved.filter(ba="PJM").select("valid", "operator_forecast").iter_rows():
        assert value == was.get(valid - timedelta(hours=1))


def test_steady_error_at_each_hour_goes_away() -> None:
    d = unbias(filings())
    ready = d.drop_nulls("operator_unbiased")
    assert (ready["operator_unbiased"] / ready["demand"] - 1).abs().max() < 1e-9
    # Half a window of days, plus the two that are not known yet, across the end of summer time.
    assert ready["day"].min() == date(2024, 9, 25) + timedelta(days=13 + 2)
    assert ready.filter(pl.col("day") == date(2024, 11, 3)).height == 25


def test_the_correction_matches_a_plain_loop() -> None:
    rng = np.random.default_rng(5)
    d = filings().with_columns(
        pl.col("operator_forecast") * pl.Series(rng.normal(1, 0.05, 24 * 60))
    )
    d = d.with_columns(  # two days of missing demand and one of placeholders
        pl.when(pl.col("day").is_between(date(2024, 10, 20), date(2024, 10, 21)))
        .then(None)
        .otherwise("demand")
        .alias("demand"),
        pl.when(pl.col("day") == date(2024, 10, 25))
        .then(9999999.0)
        .otherwise("operator_forecast")
        .alias("operator_forecast"),
    )
    got = unbias(d)
    for day, hour in ((date(2024, 10, 30), 17), (date(2024, 11, 12), 3), (date(2024, 10, 24), 0)):
        # Every hour of the target day looks back at days T-2 to T-29.
        past = d.filter(
            pl.col("hour") == hour,
            pl.col("day").is_between(day - timedelta(days=29), day - timedelta(days=2)),
            pl.col("demand").is_not_null(),
            pl.col("operator_forecast") < 9999,
        )
        ratio = float(np.median(past["demand"] / past["operator_forecast"]))
        row = got.filter(day=day, hour=hour)
        want = row["operator_forecast"][0] * ratio
        assert row["operator_unbiased"][0] == pytest.approx(want)


def test_the_correction_never_sees_the_day_before() -> None:
    d = filings()
    day = date(2024, 11, 10)
    late = pl.col("day") >= day - timedelta(days=1)
    broken = d.with_columns(pl.when(late).then(1.0).otherwise("demand").alias("demand"))
    a, b = (unbias(x).filter(day=day)["operator_unbiased"] for x in (d, broken))
    assert a.equals(b)
    assert a.null_count() == 0
