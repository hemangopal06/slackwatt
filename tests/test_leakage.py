"""The most important tests here: no feature may depend on anything after its cutoff."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta

import polars as pl
import pytest
from polars.testing import assert_frame_equal

from slackwatt.features import FEATURES, build, weather_paths
from slackwatt.regions import REGIONS

# An ordinary day, and the 25-hour day on which naive 48 h lags read past the cutoff.
DAYS = [date(2024, 10, 23), date(2024, 11, 3), date(2024, 11, 4)]


def corrupt(df: pl.DataFrame, when: pl.Expr, columns: list[str]) -> pl.DataFrame:
    return df.with_columns(pl.when(when).then(pl.col(c) * -7 + 1e6).otherwise(c).alias(c)
                           for c in columns)  # fmt: skip


@pytest.mark.parametrize("day", DAYS)
def test_features_ignore_everything_after_the_cutoff(
    day: date, demand: pl.DataFrame, mos: pl.DataFrame
) -> None:
    clean = build(demand, weather_paths(mos), day, day)

    cutoffs = clean.select("ba", "cutoff").unique()
    assert cutoffs.height == len(REGIONS)
    d = demand.join(cutoffs, on="ba")
    # Operators publish through the end of the issue day, i.e. up to local midnight of T.
    midnight = clean.group_by("ba").agg(pl.col("valid").min().alias("midnight"))
    d = d.join(midnight, on="ba")
    d = corrupt(d, pl.col("valid") >= pl.col("cutoff"), ["demand"])
    d = corrupt(d, pl.col("valid") >= pl.col("midnight"), ["operator_forecast"])
    issued = datetime.combine(day - timedelta(1), time(12))
    m = corrupt(mos, pl.col("run") > issued, ["tmp", "dpt", "wsp", "cld"])
    dirty = build(d.drop("cutoff", "midnight"), weather_paths(m), day, day)

    # Corrupted values are around a million, so this tolerance only forgives float32 rounding.
    cols = ["ba", "valid", *FEATURES]
    assert_frame_equal(clean.select(cols), dirty.select(cols), rel_tol=0, abs_tol=1e-3)
    assert not clean["demand"].equals(dirty["demand"])  # the corruption did reach the target


def test_the_check_above_can_fail(demand: pl.DataFrame, mos: pl.DataFrame) -> None:
    """Corrupting data just *before* the cutoff must move features, or the test proves nothing."""
    day = DAYS[0]
    clean = build(demand, weather_paths(mos), day, day)
    cut = clean["cutoff"].min()
    d = corrupt(demand, pl.col("valid") >= cut - timedelta(hours=24), ["demand"])
    dirty = build(d, weather_paths(mos), day, day)
    assert not clean["y_48"].equals(dirty["y_48"])
    m = corrupt(mos, pl.col("run") == datetime.combine(day - timedelta(1), time(12)), ["tmp"])
    assert not clean["tmp"].equals(build(demand, weather_paths(m), day, day)["tmp"])


@pytest.mark.parametrize(("day", "hours"), [(DAYS[0], 24), (DAYS[1], 25), (date(2025, 3, 9), 23)])
def test_clock_changes(day: date, hours: int, demand: pl.DataFrame, mos: pl.DataFrame) -> None:
    n = build(demand, weather_paths(mos), day, day).group_by("ba").len()
    n = dict(n.iter_rows())
    assert n["MISO"] == hours
    assert n["AZPS"] == 24  # Arizona does not change its clocks


def test_missing_run_falls_back_to_the_previous_one(
    demand: pl.DataFrame, mos: pl.DataFrame
) -> None:
    day = DAYS[0]
    issued = datetime.combine(day - timedelta(1), time(12))
    gone = build(demand, weather_paths(mos.filter(pl.col("run") != issued)), day, day)
    assert gone["tmp"].null_count() == 0
    late = datetime.combine(day - timedelta(2), time(12))
    two = mos.filter(~pl.col("run").is_in([issued, late]))
    assert build(demand, weather_paths(two), day, day)["tmp"].null_count() == gone.height
